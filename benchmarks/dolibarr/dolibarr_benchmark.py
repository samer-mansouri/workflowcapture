"""Reproducible Dolibarr browser benchmark.

The commands use the WorkflowCapture contract and keep all demo specific selectors here.
Live commands require an explicitly supplied private environment file and output directory.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from workflowcapture.compiler import PiProvider, compile_recording
from workflowcapture.executor import execute
from workflowcapture.recorder import Recorder
from workflowcapture.schema import Workflow

CUSTOMERS = (
    "Alder Ridge Labs", "Blue Fern Studio", "Cedar Quay Systems",
    "Dune Harbor Retail", "Elm Grove Materials", "Fox Meadow Works",
    "Granite Vale Supply",
)
FIELDS = ("name", "address", "zip", "town", "phone", "email")
DEFAULT_BASE_URL = "http://127.0.0.1:18681"


class _VerificationUsageError(ValueError):
    """Reject an invalid live invocation before private settings or browser access."""


def read_env(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE settings without interpreting shell syntax."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, separator, value = line.partition("=")
            if separator:
                values[key.strip()] = value
    return values


def benchmark_values(customer: str, index: int) -> dict[str, str]:
    """Return the deterministic synthetic data used by the verification matrix."""
    return {
        "customer_name": customer,
        "address": f"{200 + index} Sample Avenue",
        "zip": f"1234{index}",
        "town": f"Example City {index}",
        "phone": f"+1202555014{index}",
        "email": f"demo{index}@example.test",
    }


def observed_customer(record: Mapping[str, Any]) -> dict[str, Any]:
    return {field: record.get(field) for field in FIELDS}


def verification_report(*, customer: str, expected: Mapping[str, Any], before: Mapping[str, Any],
                        after: Mapping[str, Any], status: str, error: str | None,
                        duration_seconds: float) -> dict[str, Any]:
    """Build a JSON serializable independent outcome report."""
    return {
        "customer": customer,
        "status": status,
        "error": error,
        "expected": dict(expected),
        "before": dict(before),
        "after": dict(after),
        "changed": dict(before) != dict(after),
        "matches_expected": dict(after) == dict(expected),
        "duration_seconds": round(duration_seconds, 3),
    }


def _paths(output_dir: Path) -> dict[str, Path]:
    return {
        "recording": output_dir / "dolibarr-recording.json",
        "workflow": output_dir / "dolibarr-workflow.json",
        "verification": output_dir / "dolibarr-verification.json",
    }


def _selector(locator_kind: str, value: str, role: str | None = None) -> dict[str, str]:
    selector = {"kind": locator_kind, "value": value}
    if role:
        selector["role"] = role
    return selector


async def _login(page: Any, base_url: str, config: Mapping[str, str]) -> None:
    await page.goto(base_url)
    await page.locator("#username").fill(config["DOLI_ADMIN_LOGIN"])
    await page.locator("#password").fill(config["DOLI_ADMIN_PASSWORD"])
    await page.locator('button[type="submit"],input[type="submit"]').first.click()
    await page.locator("#username").wait_for(state="hidden")


def _api_key(args: argparse.Namespace) -> str:
    if args.api_key_file:
        return args.api_key_file.read_text(encoding="utf-8").strip()
    value = os.environ.get("DOLIBARR_API_KEY", "")
    if not value:
        raise ValueError("provide --api-key-file or DOLIBARR_API_KEY")
    return value


async def capture(args: argparse.Namespace) -> dict[str, Any]:
    config = read_env(args.env_file)
    base = args.base_url.rstrip("/")
    paths = _paths(args.output_dir)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=not args.headed)
        context = await browser.new_context(viewport={"width": 1440, "height": 1000})
        page = await context.new_page()
        page.set_default_timeout(args.timeout_ms)
        await _login(page, base, config)
        recorder = Recorder({base}, allow_private_origins=True)
        await recorder.start(context)
        await page.goto(base + "/societe/list.php")
        await page.locator('input[name="search_nom"]').fill("Alder Ridge Labs")
        await page.locator('[name="button_search_x"]').click()
        await page.locator("a[href*='/societe/card.php']").filter(has_text="Alder Ridge Labs").click()
        await page.get_by_text("Modify", exact=True).click()
        for field, value in (("#address", "101 Example Lane"), ("#zipcode", "12345"),
                             ("#town", "Example Harbor"), ("#phone", "+1 202 555 0137"),
                             ("#email", "operations@example.test")):
            await page.locator(field).fill(value)
        await page.locator('input[name="save"]').click()
        await page.locator('input[name="save"]').wait_for(state="hidden")
        await page.get_by_text("Example Harbor", exact=False).first.wait_for()
        recording = await recorder.stop()
        paths["recording"].write_text(json.dumps(recording, indent=2) + "\n", encoding="utf-8")
        await context.close()
        await browser.close()
    return {"recording": str(paths["recording"]), "events": len(recording["events"])}


def _resolve_selector(page: Any, selector: Mapping[str, str]) -> Any:
    kind, value = selector["kind"], selector["value"]
    if kind == "role":
        return page.get_by_role(selector["role"], name=value, exact=True)
    if kind == "label":
        return page.get_by_label(value, exact=True)
    if kind == "text":
        return page.get_by_text(value, exact=True)
    if kind == "css":
        return page.locator(value)
    raise ValueError(f"unsupported recording selector kind: {kind}")


async def replay(args: argparse.Namespace) -> dict[str, Any]:
    config = read_env(args.env_file)
    recording = json.loads(args.recording.read_text(encoding="utf-8"))
    base = args.base_url.rstrip("/")
    replayed: list[str] = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=not args.headed)
        page = await browser.new_page()
        page.set_default_timeout(args.timeout_ms)
        await _login(page, base, config)
        for event in recording["events"]:
            if not event["url"].startswith(base + "/"):
                raise ValueError("recording contains a URL outside --base-url")
            if event["kind"] == "navigate":
                source = event.get("context", {}).get("navigation_source")
                if source not in {"ui", "existing_tab"}:
                    await page.goto(event["url"])
                else:
                    continue
            else:
                match = None
                for candidate in event.get("selectors", []):
                    locator = _resolve_selector(page, candidate)
                    if await locator.count() == 1 and await locator.is_visible():
                        match = locator
                        break
                if match is None:
                    raise RuntimeError(f"no unique visible selector for event {len(replayed)}")
                if event["kind"] == "click":
                    await match.click()
                elif event["kind"] == "fill":
                    await match.fill(event["value"])
                elif event["kind"] == "select":
                    await match.select_option(event["value"])
            replayed.append(event["kind"])
        await browser.close()
    return {"recorded_events": len(recording["events"]), "replayed_actions": replayed}


class SchemaGuidedPi(PiProvider):
    async def complete(self, prompt: str) -> Any:
        schema = json.dumps(Workflow.model_json_schema(), separators=(",", ":"))
        guidance = (
            "\nAuthoritative JSON Schema:\n" + schema
            + "\nUse exact dynamic role/text selectors for the business record. "
              "Infer required string parameters for demonstrated fills. "
              'Use evidence arrays, for example "evidence": ["event 7"]. '
              "Treat navigation_source ui as an effect of the preceding action. "
              "Never navigate to or assert exact equality with observed record-specific URLs. "
              "A final visible text condition can check the parameterized contact email after saving. "
              "Every decision needs a nonempty explanation."
        )
        return await super().complete(prompt + guidance)


async def compile_workflow(args: argparse.Namespace) -> dict[str, Any]:
    recording = json.loads(args.recording.read_text(encoding="utf-8"))
    started = time.monotonic()
    provider = SchemaGuidedPi(model=args.model, timeout=args.model_timeout)
    result = await compile_recording(recording, provider)
    data = {"workflow": result.workflow.model_dump(mode="json", exclude_none=True),
            "decisions": result.decisions, "warnings": result.warnings, "usage": result.usage,
            "usage_records": getattr(provider, "usage_records", []),
            "duration_seconds": round(time.monotonic() - started, 3)}
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return {"workflow": str(args.output), "actions": len(result.workflow.actions), "usage": result.usage}


async def verify(args: argparse.Namespace) -> dict[str, Any]:
    compiled = json.loads(args.workflow.read_text(encoding="utf-8"))
    workflow = Workflow.model_validate(compiled["workflow"])
    if workflow.risk == "write" and not args.approved and not args.invalid:
        raise _VerificationUsageError(
            "write workflow requires approval; review the workflow and rerun verify with --approved"
        )
    base = args.base_url.rstrip("/")
    customer = args.customer
    index = CUSTOMERS.index(customer) + 1
    values = benchmark_values(customer, index)
    if args.variant:
        values["town"] += f" {args.variant}"
    if args.invalid and not workflow.parameters:
        raise ValueError("the compiled workflow has no parameters to test")
    inputs = {name: value for name in workflow.parameters if (value := _parameter_value(name, values)) is not None}
    config = read_env(args.env_file)
    key = _api_key(args)
    async with async_playwright() as playwright:
        api = await playwright.request.new_context(base_url=base, extra_http_headers={"DOLAPIKEY": key}, max_redirects=0)
        async def snapshot() -> dict[str, Any]:
            response = await api.get("/api/index.php/thirdparties", params={"limit": 100})
            if not response.ok:
                raise RuntimeError(f"Dolibarr REST GET failed with HTTP {response.status}")
            rows = await response.json()
            return {row["name"]: observed_customer(row) for row in rows}
        before = await snapshot()
        browser = await playwright.chromium.launch(headless=not args.headed)
        context = await browser.new_context(service_workers="block")
        page = await context.new_page()
        if not args.invalid:
            await _login(page, base, config)
        started = time.monotonic()
        result = await execute(workflow, {} if args.invalid else inputs, page, allowed_origins={base}, allow_private_origins=True, approved=args.approved,
                               evidence_dir=args.evidence_dir)
        stayed_blank = page.url == "about:blank"
        await context.close()
        after = await snapshot()
        await browser.close()
        await api.dispose()
    report = verification_report(customer=customer, expected={"name": customer, **{k: values[k] for k in FIELDS if k != "name"}},
                                 before=before[customer], after=after[customer], status=result.status, error=result.error,
                                 duration_seconds=time.monotonic() - started)
    report["other_customers_unchanged"] = all(
        before.get(name) == after.get(name) for name in before.keys() | after.keys() if name != customer
    )
    if args.invalid:
        report["invalid_rejected_without_browser_activity"] = (
            result.status == "failed" and stayed_blank and not result.events and before == after
        )
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _parameter_value(name: str, values: Mapping[str, str]) -> str | None:
    lowered = name.lower()
    if lowered in {"city", "customer_city"}:
        return values["town"]
    if "postal" in lowered:
        return values["zip"]
    for key, value in values.items():
        if key == "customer_name" and ("name" in lowered or lowered in {"customer", "company", "third_party"}):
            return value
        if key != "customer_name" and key in lowered:
            return value
    return None


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base-url", default=DEFAULT_BASE_URL)
    common.add_argument("--env-file", type=Path, required=True)
    common.add_argument("--output-dir", type=Path, default=Path("artifacts/dolibarr"))
    common.add_argument("--headed", action="store_true")
    common.add_argument("--timeout-ms", type=int, default=7000)
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    capture_parser = commands.add_parser("capture", parents=[common])
    capture_parser.set_defaults(handler=capture)
    replay_parser = commands.add_parser("replay", parents=[common])
    replay_parser.add_argument("--recording", type=Path, required=True)
    replay_parser.set_defaults(handler=replay)
    compile_parser = commands.add_parser("compile", parents=[common])
    compile_parser.add_argument("--recording", type=Path, required=True)
    compile_parser.add_argument("--output", type=Path, required=True)
    compile_parser.add_argument("--model", default="mirai/gpt-5.6-luna")
    compile_parser.add_argument("--model-timeout", type=float, default=90)
    compile_parser.set_defaults(handler=compile_workflow)
    verify_parser = commands.add_parser("verify", parents=[common])
    verify_parser.add_argument("--workflow", type=Path, required=True)
    verify_parser.add_argument("--output", type=Path, required=True)
    verify_parser.add_argument("--customer", choices=CUSTOMERS, required=True)
    verify_parser.add_argument("--api-key-file", type=Path)
    verify_parser.add_argument("--approved", action="store_true",
                               help="explicitly approve the reviewed write workflow for live execution")
    verify_parser.add_argument("--evidence-dir", type=Path)
    verify_parser.add_argument("--invalid", action="store_true",
                               help="test missing-input rejection without login; does not require --approved")
    verify_parser.add_argument("--variant", type=int, default=0)
    verify_parser.set_defaults(handler=verify)
    return root


def main(argv: list[str] | None = None) -> int:
    root = parser()
    args = root.parse_args(argv)
    base = urlsplit(args.base_url)
    if base.scheme != "http" or base.hostname != "127.0.0.1" or base.path not in ("", "/") or base.query or base.fragment or base.username or base.password:
        raise SystemExit("Dolibarr demo commands require a loopback HTTP origin")
    if hasattr(args, "output_dir"):
        args.output_dir.mkdir(parents=True, exist_ok=True)
    if args.command == "compile":
        args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.command == "verify":
        args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(args.handler(args))
    except _VerificationUsageError as exc:
        root.error(str(exc))
    print(json.dumps(result, indent=2))
    if args.command == "verify":
        if args.invalid:
            return int(not result["invalid_rejected_without_browser_activity"])
        return int(result["status"] != "succeeded" or not result["matches_expected"]
                   or not result["other_customers_unchanged"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
