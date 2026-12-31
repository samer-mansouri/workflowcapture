"""Run the customer onboarding acceptance scenario against a deployed stack.

Records a real browser session on Dolibarr, sends the recording through the public API,
executes the compiled workflow for five new customers on the background worker, and checks
every outcome through Dolibarr's own REST API rather than the status WorkflowCapture reports.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx
from playwright.async_api import async_playwright

from benchmarks.acceptance.scenario import (
    DEMONSTRATION,
    FIELDS,
    PASSWORD_PARAMETER,
    RECORDS,
    USERNAME,
    add_password_step,
    field_mismatches,
    parameter_fields,
    record_changes,
    tagged,
    with_missing_save_button,
    with_short_waits,
    with_stale_navigation,
    with_undeclared_reference,
)
from workflowcapture.recorder import Recorder

TERMINAL_STATUSES = {"succeeded", "failed", "uncertain"}
INTERACTIONS = {"click", "fill", "select"}


class AcceptanceError(RuntimeError):
    """The scenario could not continue."""


def read_env(path: Path) -> dict[str, str]:
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


class Dolibarr:
    """Read-only view of the application's customer records."""

    def __init__(self, base_url: str, api_key: str) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, headers={"DOLAPIKEY": api_key}, timeout=30)

    async def customers(self) -> dict[str, dict[str, Any]]:
        response = await self._client.get("/api/index.php/thirdparties", params={"limit": 0})
        if response.status_code == 404:
            return {}
        response.raise_for_status()
        return {str(row["id"]): row for row in response.json()}

    async def close(self) -> None:
        await self._client.aclose()


class Api:
    """The WorkflowCapture endpoints used by the scenario."""

    def __init__(self, base_url: str, project: str, key: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={"X-Project-ID": project, "Authorization": f"Bearer {key}"},
            timeout=180,
        )

    async def post(self, path: str, body: Mapping[str, Any]) -> httpx.Response:
        return await self._client.post(path, json=body)

    async def created(self, path: str, body: Mapping[str, Any]) -> dict[str, Any]:
        response = await self.post(path, body)
        if response.is_error:
            raise AcceptanceError(f"POST {path} returned {response.status_code}: {response.text[:500]}")
        return response.json()

    async def finished_execution(self, execution_id: str, timeout: float = 120) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = await self._client.get(f"/v1/executions/{execution_id}")
            response.raise_for_status()
            execution = response.json()
            if execution["status"] in TERMINAL_STATUSES:
                return execution
            await asyncio.sleep(0.5)
        raise AcceptanceError(f"execution {execution_id} did not finish within {timeout:.0f} s")

    async def close(self) -> None:
        await self._client.aclose()


async def record_demonstration(
    origin: str, address: str, login: Mapping[str, str], values: Mapping[str, str], *, headed: bool
) -> dict[str, Any]:
    """Create one customer by hand in a real browser while the recorder listens."""
    target = urlsplit(origin)
    # The browser runs on the host and the worker in a container. Mapping the container's
    # hostname gives both the same origin, so the recorded URLs are valid for the worker.
    rule = f"MAP {target.hostname}:{target.port or 80} {address}"
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=not headed, slow_mo=250 if headed else 0, args=[f"--host-resolver-rules={rule}"]
        )
        context = await browser.new_context(viewport={"width": 1440, "height": 1000})
        recorder = Recorder({origin}, allow_private_origins=True)
        await recorder.start(context)
        page = await context.new_page()
        page.set_default_timeout(20_000)
        await page.goto(f"{origin}/")
        await page.locator("#username").fill(login["DOLI_ADMIN_LOGIN"])
        await page.locator("#password").fill(login["DOLI_ADMIN_PASSWORD"])
        await page.locator('input[type="submit"]').click()
        await page.locator("#mainmenua_companies").click()
        await page.get_by_role("link", name="New Customer", exact=True).click()
        for field in FIELDS:
            await page.locator(field.css).fill(values[field.key])
        await page.locator('input[name="save"]').click()
        await page.locator('input[name="save"]').wait_for(state="hidden")
        recording = await recorder.stop()
        await browser.close()
        return recording


class Scenario:
    def __init__(self, api: Api, dolibarr: Dolibarr, login: Mapping[str, str], tag: str, output: Path) -> None:
        self.api = api
        self.dolibarr = dolibarr
        self.login = login
        self.tag = tag
        self.output = output
        self.fields: dict[str, str] = {}
        self.workflow_id = ""

    def save(self, name: str, value: Any) -> None:
        (self.output / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def inputs(self, record: Mapping[str, str]) -> dict[str, str]:
        values = {**record, USERNAME: self.login["DOLI_ADMIN_LOGIN"]}
        bound = {parameter: values[key] for parameter, key in self.fields.items()}
        return {**bound, PASSWORD_PARAMETER: self.login["DOLI_ADMIN_PASSWORD"]}

    async def compile(self, recording: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        stored = await self.api.created("/v1/recordings/raw", {"name": "Onboard a customer", "recording": recording})
        started = time.monotonic()
        draft = await self.api.created(f"/v1/recordings/{stored['id']}/compile", {})
        elapsed = time.monotonic() - started
        self.save("compiled.json", draft["definition"])
        self.fields = parameter_fields(draft["definition"])
        missing = {field.key for field in FIELDS} - set(self.fields.values())
        if missing:
            raise AcceptanceError(f"compiled workflow has no parameter for: {', '.join(sorted(missing))}")
        self.workflow_id = f"onboard-customer-{self.tag.lower()}"
        workflow = {**add_password_step(draft["definition"]), "id": self.workflow_id}
        self.save("workflow.json", workflow)
        return workflow, {
            "model": draft["model"],
            "seconds": round(elapsed, 2),
            "usage": draft["usage"],
            "actions": len(draft["definition"]["actions"]),
            "parameters": sorted(draft["parameters"]),
            "postconditions": draft["definition"]["postconditions"],
            "warnings": draft["warnings"],
        }

    async def save_version(self, workflow: Mapping[str, Any]) -> int:
        return (await self.api.created("/v1/recordings", {"workflow": workflow}))["version"]

    async def run(self, version: int, inputs: Mapping[str, str]) -> dict[str, Any]:
        queued = await self.api.created(
            f"/v1/workflows/{self.workflow_id}/versions/{version}/executions",
            {"inputs": inputs, "approved": True, "timeout_seconds": 90},
        )
        return await self.api.finished_execution(queued["id"])

    async def onboard(self, version: int, record: Mapping[str, str]) -> dict[str, Any]:
        """Run the workflow for one customer and compare the application's state before and after."""
        before = await self.dolibarr.customers()
        started = time.monotonic()
        execution = await self.run(version, self.inputs(record))
        elapsed = time.monotonic() - started
        after = await self.dolibarr.customers()
        changes = record_changes(before, after)
        only_one_added = len(changes["added"]) == 1 and not changes["removed"] and not changes["modified"]
        mismatches = field_mismatches(record, after[changes["added"][0]]) if only_one_added else None
        return {
            "customer": record["name"],
            "execution_id": execution["id"],
            "reported_status": execution["status"],
            "error": execution["error"],
            "seconds": round(elapsed, 2),
            "application_changes": changes,
            "field_mismatches": mismatches,
            "repaired_steps": [
                event["action_id"]
                for event in execution["events"]
                if event["event_type"] == "recovery" and event["status"] == "repaired"
            ],
            "passed": execution["status"] == "succeeded" and only_one_added and not mismatches,
        }

    async def recover(self, workflow: Mapping[str, Any]) -> dict[str, Any]:
        """Break a navigation step and expect the worker to repair it from the earlier version."""
        version = await self.save_version(with_stale_navigation(workflow))
        result = await self.onboard(version, tagged(RECORDS[0], f"{self.tag}-R"))
        return {**result, "passed": result["passed"] and len(result["repaired_steps"]) == 1}

    async def unchanged(self, name: str, expected: str, observed: Any, before: Mapping[str, Any], **detail: Any) -> dict[str, Any]:
        changes = record_changes(before, await self.dolibarr.customers())
        return {
            "check": name,
            "expected": expected,
            "observed": observed,
            **detail,
            "application_changes": changes,
            "passed": observed in expected.split(" or ") and not any(changes.values()),
        }

    async def failure_checks(self, workflow: Mapping[str, Any], version: int) -> list[dict[str, Any]]:
        valid = self.inputs(tagged(RECORDS[0], f"{self.tag}-X"))
        path = f"/v1/workflows/{self.workflow_id}/versions/{version}/executions"
        before = await self.dolibarr.customers()
        name_parameter = next(parameter for parameter, key in self.fields.items() if key == "name")
        email_parameter = next(parameter for parameter, key in self.fields.items() if key == "email")
        results = []

        response = await self.api.post(path, {
            "inputs": {key: value for key, value in valid.items() if key != name_parameter}, "approved": True,
        })
        results.append(await self.unchanged("missing required input", "422", str(response.status_code), before))

        response = await self.api.post(path, {"inputs": valid, "approved": False})
        results.append(await self.unchanged("write without approval", "409", str(response.status_code), before))

        response = await self.api.post("/v1/recordings", {"workflow": with_undeclared_reference(workflow)})
        results.append(await self.unchanged("invalid workflow definition", "422", str(response.status_code), before))

        quick = await self.save_version(with_short_waits(workflow))
        execution = await self.run(quick, {**valid, email_parameter: "not-an-email"})
        results.append(await self.unchanged(
            "input refused by the application", "uncertain", execution["status"], before, error=execution["error"],
        ))

        execution = await self.run(quick, {**valid, PASSWORD_PARAMETER: "incorrect-password"})
        results.append(await self.unchanged(
            "unexpected state after a rejected sign-in", "failed or uncertain", execution["status"], before,
            error=execution["error"],
        ))

        broken = await self.save_version(with_missing_save_button(workflow))
        execution = await self.run(broken, valid)
        results.append(await self.unchanged(
            "missing Save button", "failed or uncertain", execution["status"], before, error=execution["error"],
        ))
        # Leave the working definition as the latest version.
        await self.save_version(workflow)
        return results


async def run(args: argparse.Namespace) -> dict[str, Any]:
    login = read_env(args.env_file)
    api = Api(args.api_url, args.project, os.environ["WORKFLOWCAPTURE_PROJECT_KEY"])
    dolibarr = Dolibarr(f"http://{args.target_address}", args.dolibarr_key_file.read_text(encoding="utf-8").strip())
    args.output_dir.mkdir(parents=True, exist_ok=True)
    scenario = Scenario(api, dolibarr, login, args.tag, args.output_dir)
    try:
        recording = await record_demonstration(
            args.target_origin, args.target_address, login, tagged(DEMONSTRATION, args.tag), headed=args.headed
        )
        scenario.save("recording.json", recording)
        interactions = sum(event["kind"] in INTERACTIONS for event in recording["events"])
        print(f"recorded {interactions} interactions in {len(recording['events'])} events")

        workflow, compilation = await scenario.compile(recording)
        version = await scenario.save_version(workflow)
        print(f"compiled {compilation['actions']} actions, {len(compilation['parameters'])} parameters")

        runs = []
        for record in RECORDS:
            result = await scenario.onboard(version, tagged(record, args.tag))
            runs.append(result)
            print(f"{'PASS' if result['passed'] else 'FAIL'}  {result['customer']}: {result['reported_status']}")
        recovery = await scenario.recover(workflow)
        print(f"{'PASS' if recovery['passed'] else 'FAIL'}  stale navigation step: "
              f"{recovery['reported_status']}, repaired {recovery['repaired_steps']}")
        checks = await scenario.failure_checks(workflow, version)
        for check in checks:
            print(f"{'PASS' if check['passed'] else 'FAIL'}  {check['check']}: {check['observed']}")
    finally:
        await api.close()
        await dolibarr.close()

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tag": args.tag,
        "recording": {"events": len(recording["events"]), "interactions": interactions},
        "compilation": compilation,
        "runs": runs,
        "recovery": recovery,
        "failure_checks": checks,
        "passed": interactions >= 10 and all(item["passed"] for item in [*runs, recovery, *checks]),
    }
    scenario.save("report.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", type=Path, required=True, help="Dolibarr demo env file")
    parser.add_argument("--dolibarr-key-file", type=Path, help="defaults to dolibarr-api-key beside the env file")
    parser.add_argument("--api-url", default="http://127.0.0.1:18000")
    parser.add_argument("--project", default="demo-project")
    parser.add_argument("--target-origin", default="http://workflowcapture-dolibarr-app-1")
    parser.add_argument("--target-address", default="127.0.0.1:18681", help="host address of the same application")
    parser.add_argument("--tag", default=datetime.now(timezone.utc).strftime("%m%d%H%M%S"))
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/acceptance"))
    parser.add_argument("--headed", action="store_true", help="show the browser while recording")
    args = parser.parse_args()
    args.dolibarr_key_file = args.dolibarr_key_file or args.env_file.with_name("dolibarr-api-key")
    if not os.environ.get("WORKFLOWCAPTURE_PROJECT_KEY"):
        parser.error("set WORKFLOWCAPTURE_PROJECT_KEY to the project's API key")
    try:
        report = asyncio.run(run(args))
    except AcceptanceError as exc:
        print(f"acceptance scenario stopped: {exc}", file=sys.stderr)
        return 1
    print(f"{'PASSED' if report['passed'] else 'FAILED'}: report written to {args.output_dir / 'report.json'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
