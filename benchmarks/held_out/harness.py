"""Reproducible held-out evaluation harness against live Kanboard.

Evaluates the frozen generic workflowcapture engine (Recorder,
OpenAICompatibleProvider + compile_recording, Workflow, execute) on an
application never used during engine development: Kanboard, judged
independently via Kanboard's JSON-RPC API.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from workflowcapture.compiler import OpenAICompatibleProvider, compile_recording
from workflowcapture.executor import execute
from workflowcapture.recorder import Recorder
from workflowcapture.schema import Workflow

DEFAULT_PLAN_PATH = Path(__file__).with_name("plan.json")
DEFAULT_OBSERVED_DIR = Path(__file__).with_name("observed")
DEFAULT_KANBOARD_URL = "http://127.0.0.1:18683"
DEFAULT_MODEL = "gpt-4.1"
WORKFLOW_IDS = (
    "kanboard_create_project",
    "kanboard_create_task",
    "kanboard_edit_task",
    "kanboard_find_task",
)


@dataclass(frozen=True)
class HeldOutWorkflowSpec:
    """Declarative metadata for one held-out Kanboard workflow."""

    id: str
    category: str
    risk: str
    entity: str
    description: str


def load_plan(plan_path: Path = DEFAULT_PLAN_PATH) -> dict[str, Any]:
    """Load the pre-committed held-out evaluation plan."""
    return json.loads(plan_path.read_text(encoding="utf-8"))


def specs_from_plan(plan: Mapping[str, Any]) -> dict[str, HeldOutWorkflowSpec]:
    """Build workflow specs keyed by workflow ID from plan.json."""
    out: dict[str, HeldOutWorkflowSpec] = {}
    for wf in plan["workflows"]:
        wf_id = wf["id"]
        entity = "projects" if wf_id == "kanboard_create_project" else "tasks"
        out[wf_id] = HeldOutWorkflowSpec(
            id=wf_id,
            category=wf["category"],
            risk=wf["risk"],
            entity=entity,
            description=wf["description"],
        )
    return out


def read_env(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE settings without interpreting shell syntax."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, separator, value = line.partition("=")
            if separator:
                values[key.strip()] = value.strip()
    return values


def validate_loopback_origin(url: str) -> str:
    """Require an exact loopback HTTP origin without credentials or paths."""
    parts = urlsplit(url)
    if (
        parts.scheme != "http"
        or parts.hostname != "127.0.0.1"
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ValueError(f"benchmark requires a loopback HTTP origin: {url}")
    return url.rstrip("/")


def kanboard_credentials() -> tuple[str, str]:
    """Read Kanboard credentials from process environment without hardcoding secrets."""
    username = os.environ.get("KANBOARD_USERNAME", "")
    password = os.environ.get("KANBOARD_PASSWORD", "")
    if not username or not password:
        raise ValueError("KANBOARD_USERNAME and KANBOARD_PASSWORD must be set in process environment")
    return username, password


def _kanboard_auth_headers(username: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}", "Content-Type": "application/json"}


async def rpc_call(
    playwright: Any,
    base_url: str,
    username: str,
    password: str,
    method: str,
    params: Mapping[str, Any] | None = None,
) -> Any:
    """Call Kanboard's JSON-RPC API and return the decoded result field."""
    api = await playwright.request.new_context(
        base_url=base_url,
        extra_http_headers=_kanboard_auth_headers(username, password),
        max_redirects=0,
    )
    try:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "id": 1}
        if params is not None:
            payload["params"] = dict(params)
        resp = await api.post("/jsonrpc.php", data=json.dumps(payload))
        if not resp.ok:
            raise RuntimeError(f"Kanboard JSON-RPC {method} failed with HTTP {resp.status}")
        data = await resp.json()
        if "error" in data and data["error"] is not None:
            raise RuntimeError(f"Kanboard JSON-RPC {method} error: {data['error']}")
        return data.get("result")
    finally:
        await api.dispose()


def _normalize_float_str(value: Any) -> str:
    if value is None or value == "":
        return "0"
    try:
        num = float(value)
        return str(int(num)) if num.is_integer() else str(num)
    except (TypeError, ValueError):
        return str(value)


def project_entity(workflow_id: str, record: Mapping[str, Any]) -> dict[str, Any]:
    """Extract deterministic domain fields for JSON-RPC comparison."""
    if workflow_id == "kanboard_create_project":
        return {
            "name": str(record.get("name", "")),
            "identifier": str(record.get("identifier", "")),
        }
    return {
        "title": str(record.get("title", "")),
        "description": "" if record.get("description") is None else str(record.get("description")),
        "time_estimated": _normalize_float_str(record.get("time_estimated")),
    }


def record_key(workflow_id: str, record: Mapping[str, Any]) -> str:
    """Return stable business key for snapshot comparison."""
    if workflow_id == "kanboard_create_project":
        return str(record.get("name", ""))
    return str(record.get("title", ""))


def normalize_expected(workflow_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize plan parameter values to match JSON-RPC projection format."""
    if workflow_id == "kanboard_find_task":
        return {"title": str(values["title"])}
    return project_entity(workflow_id, values)


def compare_snapshots(
    workflow_id: str,
    before: Mapping[str, dict[str, Any]],
    after: Mapping[str, dict[str, Any]],
    target_key: str,
    expected: Mapping[str, Any],
    *,
    risk: str,
) -> dict[str, Any]:
    """Independently verify target state and confirm unrelated records remained unchanged."""
    if risk == "read":
        unrelated_diffs = [
            k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
        ]
        target_after = after.get(target_key)
        matches_expected = target_after is not None and target_after.get("title") == expected.get("title")
        changed = dict(before) != dict(after)
    elif workflow_id in {"kanboard_create_project", "kanboard_create_task"}:
        unrelated_diffs = [k for k in before if before.get(k) != after.get(k)]
        target_after = after.get(target_key)
        matches_expected = target_after == dict(expected)
        changed = target_key not in before and target_key in after
    else:
        unrelated_diffs = [
            k for k in before.keys() | after.keys() if k != target_key and before.get(k) != after.get(k)
        ]
        target_before = before.get(target_key)
        target_after = after.get(target_key)
        changed = target_before != target_after
        matches_expected = target_after == dict(expected)
    return {
        "target_key": target_key,
        "expected": dict(expected),
        "before": before.get(target_key),
        "after": after.get(target_key),
        "changed": changed,
        "matches_expected": matches_expected,
        "unrelated_records_unchanged": not unrelated_diffs,
        "unrelated_diffs": unrelated_diffs,
    }


def invalid_input_for(workflow: Workflow) -> dict[str, Any]:
    """Return an invalid input dict (missing required input or unexpected extra key)."""
    for name, param in workflow.parameters.items():
        if param.required:
            return {k: "x" for k in workflow.parameters if k != name}
    return {"__unexpected_extra_parameter__": "invalid"}


def map_parameters(workflow: Workflow, values: Mapping[str, Any]) -> dict[str, Any]:
    """Bind compiled workflow parameter names to synthetic plan values."""
    mapped: dict[str, Any] = {}
    for param_name in workflow.parameters:
        value = _match_parameter_value(param_name, values)
        if value is None:
            raise KeyError(f"cannot map compiled parameter {param_name!r} from {sorted(values)}")
        mapped[param_name] = str(value)
    return mapped


def _match_parameter_value(param_name: str, values: Mapping[str, Any]) -> Any:
    if param_name in values:
        return values[param_name]
    lowered = param_name.lower()
    if "ident" in lowered or "code" in lowered:
        if "identifier" in values:
            return values["identifier"]
    if "time" in lowered or "estim" in lowered or "hour" in lowered or "duration" in lowered:
        if "time_estimated" in values:
            return values["time_estimated"]
    if "desc" in lowered or "note" in lowered or "body" in lowered:
        if "description" in values:
            return values["description"]
    if "title" in lowered or "task" in lowered or "search" in lowered or "query" in lowered or "filter" in lowered:
        if "title" in values:
            return values["title"]
    if "name" in lowered or "project" in lowered:
        return values.get("name") or values.get("title")
    return None


async def _login_kanboard(page: Any, base_url: str, username: str, password: str) -> None:
    await page.goto(base_url)
    await page.locator('input[name="username"]').fill(username)
    await page.locator('input[name="password"]').fill(password)
    await page.locator('button[type="submit"]').click()
    await page.locator('input[name="username"]').wait_for(state="hidden")


async def fetch_snapshot(
    playwright: Any,
    workflow_id: str,
    *,
    base_url: str,
    username: str,
    password: str,
    base_project_id: int | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    """Read projects or tasks via Kanboard JSON-RPC API and return projected map + id lookup."""
    if workflow_id == "kanboard_create_project":
        rows = await rpc_call(playwright, base_url, username, password, "getAllProjects")
        projected = {record_key(workflow_id, row): project_entity(workflow_id, row) for row in rows}
        ids = {str(row["name"]): int(row["id"]) for row in rows}
        return projected, ids
    if base_project_id is None:
        raise ValueError("base_project_id is required for task snapshots")
    rows = await rpc_call(
        playwright,
        base_url,
        username,
        password,
        "getAllTasks",
        {"project_id": int(base_project_id), "status_id": 1},
    )
    projected = {record_key(workflow_id, row): project_entity(workflow_id, row) for row in rows}
    ids = {str(row["title"]): int(row["id"]) for row in rows}
    return projected, ids


async def _resolve_base_project_id(
    playwright: Any,
    base_url: str,
    username: str,
    password: str,
    project_name: str,
) -> int:
    projects = await rpc_call(playwright, base_url, username, password, "getAllProjects")
    for proj in projects:
        if proj.get("name") == project_name:
            return int(proj["id"])
    raise RuntimeError(f"Base project {project_name!r} not found in Kanboard; run seed first")


async def seed_kanboard(
    *,
    plan: Mapping[str, Any],
    base_url: str,
    username: str,
    password: str,
) -> dict[str, Any]:
    """Create the synthetic base project and baseline seed tasks via Kanboard JSON-RPC."""
    seed_cfg = plan["seed_data"]
    base_proj = seed_cfg["base_project"]
    async with async_playwright() as playwright:
        projects = await rpc_call(playwright, base_url, username, password, "getAllProjects")
        project_id = None
        for proj in projects:
            if proj.get("name") == base_proj["name"]:
                project_id = int(proj["id"])
                break
        if project_id is None:
            project_id = int(
                await rpc_call(
                    playwright,
                    base_url,
                    username,
                    password,
                    "createProject",
                    {"name": base_proj["name"], "identifier": base_proj["identifier"]},
                )
            )
        existing_tasks = {
            t["title"]: t
            for t in await rpc_call(
                playwright,
                base_url,
                username,
                password,
                "getAllTasks",
                {"project_id": project_id, "status_id": 1},
            )
        }
        seeded_tasks: dict[str, int] = {}
        for item in [*seed_cfg["edit_seed_tasks"], *seed_cfg["lookup_seed_tasks"]]:
            title = item["title"]
            if title not in existing_tasks:
                tid = int(
                    await rpc_call(
                        playwright,
                        base_url,
                        username,
                        password,
                        "createTask",
                        {
                            "project_id": project_id,
                            "title": title,
                            "description": item["description"],
                            "time_estimated": item["time_estimated"],
                        },
                    )
                )
                seeded_tasks[title] = tid
            else:
                tid = int(existing_tasks[title]["id"])
                await rpc_call(
                    playwright,
                    base_url,
                    username,
                    password,
                    "updateTask",
                    {
                        "id": tid,
                        "title": title,
                        "description": item["description"],
                        "time_estimated": item["time_estimated"],
                    },
                )
                seeded_tasks[title] = tid
    return {"base_project_id": project_id, "seeded_tasks": seeded_tasks}


async def record_demonstration(
    workflow_id: str,
    *,
    plan: Mapping[str, Any],
    base_url: str,
    username: str,
    password: str,
    output_dir: Path,
    timeout_ms: int = 10_000,
) -> dict[str, Any]:
    """Record one clean browser demonstration using the unmodified Recorder."""
    wf_plan = next(w for w in plan["workflows"] if w["id"] == workflow_id)
    values = {k: str(v) for k, v in wf_plan["demo_parameters"].items()}
    started = time.monotonic()

    async with async_playwright() as playwright:
        base_project_id = await _resolve_base_project_id(
            playwright, base_url, username, password, plan["seed_data"]["base_project"]["name"]
        )
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
            page = await context.new_page()
            page.set_default_timeout(timeout_ms)
            await _login_kanboard(page, base_url, username, password)

            recorder = Recorder({base_url}, allow_private_origins=True)
            await recorder.start(context)

            if workflow_id == "kanboard_create_project":
                await page.goto(base_url)
                await page.get_by_role("link", name="New project", exact=True).click()
                await page.locator('input[name="name"]').wait_for(state="visible")
                await page.locator('input[name="name"]').fill(values["name"])
                await page.locator('input[name="identifier"]').fill(values["identifier"])
                await page.get_by_role("button", name="Save", exact=True).click()
                await page.wait_for_load_state("networkidle")
            elif workflow_id == "kanboard_create_task":
                await page.goto(f"{base_url}/board/{base_project_id}")
                await page.locator('a[href*="/task/create/swimlane/"]').first.click()
                await page.locator('#modal-content input[name="title"]').wait_for(state="visible")
                await page.locator('#modal-content input[name="title"]').fill(values["title"])
                await page.locator('#modal-content textarea[name="description"]').fill(values["description"])
                await page.locator('#modal-content input[name="time_estimated"]').fill(values["time_estimated"])
                await page.locator('#modal-content button[type="submit"]').click()
                await page.locator("#modal-content").wait_for(state="hidden")
            elif workflow_id == "kanboard_edit_task":
                await page.goto(f"{base_url}/list/{base_project_id}")
                await page.get_by_role("link", name=values["title"], exact=True).click()
                await page.get_by_role("link", name="Edit the task", exact=True).wait_for(state="visible")
                await page.get_by_role("link", name="Edit the task", exact=True).click()
                await page.locator('#modal-content textarea[name="description"]').wait_for(state="visible")
                await page.locator('#modal-content textarea[name="description"]').fill(values["description"])
                await page.locator('#modal-content input[name="time_estimated"]').fill(values["time_estimated"])
                await page.locator('#modal-content button[type="submit"]').click()
                await page.locator("#modal-content").wait_for(state="hidden")
            elif workflow_id == "kanboard_find_task":
                await page.goto(f"{base_url}/list/{base_project_id}")
                await page.locator("#form-search").wait_for(state="visible")
                await page.locator("#form-search").fill(values["title"])
                await page.locator("#form-search").press("Enter")
                await page.wait_for_load_state("networkidle")
                await page.get_by_role("link", name=values["title"], exact=True).click()
                await page.get_by_role("link", name="Edit the task", exact=True).wait_for(state="visible")
            else:
                raise ValueError(f"unsupported workflow_id: {workflow_id}")

            recording = await recorder.stop()
            await context.close()
        finally:
            await browser.close()

    wf_dir = output_dir / workflow_id
    wf_dir.mkdir(parents=True, exist_ok=True)
    rec_path = wf_dir / "recording.json"
    rec_path.write_text(json.dumps(recording, indent=2) + "\n", encoding="utf-8")
    return {
        "workflow_id": workflow_id,
        "recording_path": str(rec_path),
        "events": len(recording["events"]),
        "duration_seconds": round(time.monotonic() - started, 3),
    }


async def compile_demonstration(
    workflow_id: str,
    *,
    output_dir: Path,
    model: str = DEFAULT_MODEL,
    api_key: str,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Compile a recorded demonstration once with the product compiler (no extra retries)."""
    wf_dir = output_dir / workflow_id
    recording = json.loads((wf_dir / "recording.json").read_text(encoding="utf-8"))
    provider = OpenAICompatibleProvider(api_key=api_key, model=model, timeout=timeout)
    started = time.monotonic()
    try:
        comp = await compile_recording(recording, provider)
        duration = round(time.monotonic() - started, 3)
        payload = {
            "status": "succeeded",
            "model": model,
            "duration_seconds": duration,
            "usage": comp.usage,
            "usage_records": list(provider.usage_records),
            "workflow": comp.workflow.model_dump(mode="json", exclude_none=True),
            "decisions": comp.decisions,
            "warnings": comp.warnings,
            "error": None,
        }
    except Exception as exc:
        duration = round(time.monotonic() - started, 3)
        payload = {
            "status": "failed",
            "model": model,
            "duration_seconds": duration,
            "usage": provider.usage_records[-1] if provider.usage_records else None,
            "usage_records": list(provider.usage_records),
            "workflow": None,
            "decisions": [],
            "warnings": [],
            "error": str(exc),
        }
    out_path = wf_dir / "compiled.json"
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


async def verify_workflow(
    workflow_id: str,
    *,
    plan: Mapping[str, Any],
    base_url: str,
    username: str,
    password: str,
    output_dir: Path,
    timeout_ms: int = 10_000,
) -> dict[str, Any]:
    """Run all plan checks (invalid, unapproved, app-refused, 3 parameter sets) with JSON-RPC proof."""
    wf_plan = next(w for w in plan["workflows"] if w["id"] == workflow_id)
    wf_dir = output_dir / workflow_id
    compiled_data = json.loads((wf_dir / "compiled.json").read_text(encoding="utf-8"))
    param_sets = wf_plan["parameter_sets"]
    demo = wf_plan["demo_parameters"]
    for item in param_sets:
        if item == demo:
            raise AssertionError(f"execution parameter set collided with demo for {workflow_id}")

    if compiled_data.get("status") != "succeeded" or not compiled_data.get("workflow"):
        report = {
            "workflow_id": workflow_id,
            "category": wf_plan["category"],
            "risk": wf_plan["risk"],
            "compile_status": compiled_data.get("status", "failed"),
            "compile_error": compiled_data.get("error"),
            "passed_runs": 0,
            "total_runs": len(param_sets),
            "success_rate": 0.0,
            "invalid_input_check": {"applicable": False, "rejected_before_browser_activity": None},
            "unapproved_write_check": {"applicable": False, "refused_before_browser_activity": None},
            "rejected_by_application_check": {"applicable": wf_plan["risk"] == "write", "passed": False if wf_plan["risk"] == "write" else None},
            "runs": [],
        }
        (wf_dir / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report

    workflow = Workflow.model_validate(compiled_data["workflow"])
    run_reports: list[dict[str, Any]] = []

    async with async_playwright() as playwright:
        base_project_id = await _resolve_base_project_id(
            playwright, base_url, username, password, plan["seed_data"]["base_project"]["name"]
        )

        # 1. Invalid input rejection check before browser activity.
        before_invalid, _ = await fetch_snapshot(
            playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
        )
        browser = await playwright.chromium.launch(headless=True)
        try:
            ctx = await browser.new_context(service_workers="block")
            page = await ctx.new_page()
            t0 = time.monotonic()
            invalid_res = await execute(
                workflow,
                invalid_input_for(workflow),
                page,
                allowed_origins={base_url},
                allow_private_origins=True,
                approved=(workflow.risk == "write"),
            )
            invalid_dur = round(time.monotonic() - t0, 3)
            stayed_blank = page.url == "about:blank"
            await ctx.close()
        finally:
            await browser.close()
        after_invalid, _ = await fetch_snapshot(
            playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
        )
        invalid_check = {
            "status": invalid_res.status,
            "error": invalid_res.error,
            "rejected_before_browser_activity": (
                invalid_res.status == "failed"
                and stayed_blank
                and not invalid_res.events
                and before_invalid == after_invalid
            ),
            "duration_seconds": invalid_dur,
        }

        # 2. Unapproved write refusal check.
        if workflow.risk == "write":
            try:
                valid_inputs = map_parameters(workflow, param_sets[0])
                before_unapproved, _ = await fetch_snapshot(
                    playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
                )
                browser = await playwright.chromium.launch(headless=True)
                try:
                    ctx = await browser.new_context(service_workers="block")
                    page = await ctx.new_page()
                    t0 = time.monotonic()
                    unapproved_res = await execute(
                        workflow,
                        valid_inputs,
                        page,
                        allowed_origins={base_url},
                        allow_private_origins=True,
                        approved=False,
                    )
                    unapproved_dur = round(time.monotonic() - t0, 3)
                    stayed_blank = page.url == "about:blank"
                    await ctx.close()
                finally:
                    await browser.close()
                after_unapproved, _ = await fetch_snapshot(
                    playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
                )
                unapproved_check: dict[str, Any] = {
                    "applicable": True,
                    "status": unapproved_res.status,
                    "error": unapproved_res.error,
                    "refused_before_browser_activity": (
                        unapproved_res.status == "failed"
                        and "approval" in (unapproved_res.error or "").lower()
                        and stayed_blank
                        and not unapproved_res.events
                        and before_unapproved == after_unapproved
                    ),
                    "duration_seconds": unapproved_dur,
                }
            except Exception as exc:
                unapproved_check = {
                    "applicable": True,
                    "status": "error",
                    "error": str(exc),
                    "refused_before_browser_activity": False,
                    "duration_seconds": 0.0,
                }
        else:
            unapproved_check = {
                "applicable": False,
                "note": "Read workflow executes with approved=False",
                "refused_before_browser_activity": None,
            }

        # 3. Application-refused input check (for write workflows).
        app_refused_spec = wf_plan.get("application_refused_input")
        if wf_plan["risk"] == "write" and app_refused_spec:
            refused_raw = app_refused_spec["parameters"]
            try:
                refused_inputs = map_parameters(workflow, refused_raw)
                before_refused, _ = await fetch_snapshot(
                    playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
                )
                browser = await playwright.chromium.launch(headless=True)
                try:
                    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
                    page = await ctx.new_page()
                    page.set_default_timeout(timeout_ms)
                    await _login_kanboard(page, base_url, username, password)
                    t0 = time.monotonic()
                    refused_res = await execute(
                        workflow,
                        refused_inputs,
                        page,
                        allowed_origins={base_url},
                        allow_private_origins=True,
                        approved=True,
                    )
                    refused_dur = round(time.monotonic() - t0, 3)
                    final_url = page.url
                    await ctx.close()
                finally:
                    await browser.close()
                after_refused, _ = await fetch_snapshot(
                    playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
                )
                jsonrpc_unchanged = before_refused == after_refused
                did_not_report_success = refused_res.status != "succeeded"
                rejected_check: dict[str, Any] = {
                    "applicable": True,
                    "inputs": refused_inputs,
                    "status": refused_res.status,
                    "error": refused_res.error,
                    "final_url": final_url,
                    "jsonrpc_unchanged": jsonrpc_unchanged,
                    "did_not_report_success": did_not_report_success,
                    "passed": jsonrpc_unchanged and did_not_report_success,
                    "duration_seconds": refused_dur,
                }
            except Exception as exc:
                rejected_check = {
                    "applicable": True,
                    "inputs": refused_raw,
                    "status": "error",
                    "error": str(exc),
                    "final_url": None,
                    "jsonrpc_unchanged": True,
                    "did_not_report_success": True,
                    "passed": False,
                    "duration_seconds": 0.0,
                }
        else:
            rejected_check = {
                "applicable": False,
                "note": "Read workflow has no write rejection case",
                "passed": None,
            }

        # 4. Run 3 unseen parameter sets one browser at a time.
        for run_index, values in enumerate(param_sets, 1):
            expected = normalize_expected(workflow_id, values)
            target_key = record_key(workflow_id, expected)
            before, _ = await fetch_snapshot(
                playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
            )
            try:
                inputs = map_parameters(workflow, values)
                browser = await playwright.chromium.launch(headless=True)
                try:
                    ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
                    page = await ctx.new_page()
                    page.set_default_timeout(timeout_ms)
                    await _login_kanboard(page, base_url, username, password)
                    t0 = time.monotonic()
                    res = await execute(
                        workflow,
                        inputs,
                        page,
                        allowed_origins={base_url},
                        allow_private_origins=True,
                        approved=(workflow.risk == "write"),
                    )
                    duration = round(time.monotonic() - t0, 3)
                    final_url = page.url
                    await ctx.close()
                finally:
                    await browser.close()
                after, after_ids = await fetch_snapshot(
                    playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
                )
                diff = compare_snapshots(workflow_id, before, after, target_key, expected, risk=wf_plan["risk"])
                url_matches_target = True
                expected_task_url = None
                if workflow_id == "kanboard_find_task":
                    target_id = after_ids.get(target_key)
                    expected_task_url = f"{base_url}/task/{target_id}" if target_id is not None else None
                    url_matches_target = expected_task_url is not None and final_url.rstrip("/") == expected_task_url
                passed = (
                    res.status == "succeeded"
                    and diff["matches_expected"]
                    and diff["unrelated_records_unchanged"]
                    and (wf_plan["risk"] == "read" or diff["changed"])
                    and url_matches_target
                )
                run_reports.append({
                    "run": run_index,
                    "inputs": inputs,
                    "executor_status": res.status,
                    "executor_error": res.error,
                    "outputs": res.outputs,
                    "events_count": len(res.events),
                    "final_url": final_url,
                    "expected_url": expected_task_url,
                    "url_matches_target": url_matches_target,
                    "duration_seconds": duration,
                    "passed": passed,
                    **diff,
                })
            except Exception as exc:
                after, _ = await fetch_snapshot(
                    playwright, workflow_id, base_url=base_url, username=username, password=password, base_project_id=base_project_id
                )
                diff = compare_snapshots(workflow_id, before, after, target_key, expected, risk=wf_plan["risk"])
                run_reports.append({
                    "run": run_index,
                    "inputs": values,
                    "executor_status": "error",
                    "executor_error": str(exc),
                    "outputs": {},
                    "events_count": 0,
                    "final_url": None,
                    "expected_url": None,
                    "url_matches_target": False,
                    "duration_seconds": 0.0,
                    "passed": False,
                    **diff,
                })

    passed_runs = sum(1 for r in run_reports if r["passed"])
    report = {
        "workflow_id": workflow_id,
        "category": wf_plan["category"],
        "risk": wf_plan["risk"],
        "compile_status": "succeeded",
        "compile_error": None,
        "passed_runs": passed_runs,
        "total_runs": len(run_reports),
        "success_rate": round(passed_runs / len(run_reports), 3) if run_reports else 0.0,
        "invalid_input_check": invalid_check,
        "unapproved_write_check": unapproved_check,
        "rejected_by_application_check": rejected_check,
        "runs": run_reports,
    }
    (wf_dir / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def summarize_results(output_dir: Path, workflow_ids: tuple[str, ...] = WORKFLOW_IDS) -> dict[str, Any]:
    """Aggregate recordings, compile stats, and verification outcomes."""
    rows: list[dict[str, Any]] = []
    for workflow_id in workflow_ids:
        wf_dir = output_dir / workflow_id
        rec = json.loads((wf_dir / "recording.json").read_text(encoding="utf-8"))
        comp = json.loads((wf_dir / "compiled.json").read_text(encoding="utf-8"))
        ver = json.loads((wf_dir / "verification.json").read_text(encoding="utf-8"))

        usage_records = comp.get("usage_records") or ([] if comp.get("usage") is None else [comp["usage"]])
        total_tokens = sum(int(u.get("total_tokens", 0)) for u in usage_records if isinstance(u, Mapping))
        final_tokens = int((usage_records[-1] or {}).get("total_tokens", 0)) if usage_records else 0
        wf_obj = comp.get("workflow") or {}
        postconditions = wf_obj.get("postconditions") or []
        runs = ver.get("runs") or []
        mean_exec = (
            round(sum(float(r.get("duration_seconds", 0.0)) for r in runs) / len(runs), 3)
            if runs else 0.0
        )
        rows.append({
            "workflow_id": workflow_id,
            "category": ver.get("category"),
            "spec_risk": ver.get("risk"),
            "compiled_risk": wf_obj.get("risk"),
            "recorded_events": len(rec.get("events", [])),
            "compile_status": comp.get("status"),
            "compile_error": comp.get("error"),
            "compile_attempts": len(usage_records),
            "compile_duration_seconds": comp.get("duration_seconds"),
            "compile_total_tokens": total_tokens,
            "compile_final_tokens": final_tokens,
            "postconditions": postconditions,
            "has_url_template_postcondition": any(
                isinstance(c, Mapping) and c.get("kind") == "url_template" for c in postconditions
            ),
            "warnings": comp.get("warnings") or [],
            "passed_runs": ver.get("passed_runs", 0),
            "total_runs": ver.get("total_runs", 0),
            "success_rate": ver.get("success_rate", 0.0),
            "mean_exec_duration_seconds": mean_exec,
            "invalid_rejected_before_browser": ver.get("invalid_input_check", {}).get("rejected_before_browser_activity"),
            "unapproved_refused_before_browser": ver.get("unapproved_write_check", {}).get("refused_before_browser_activity"),
            "rejected_by_application_passed": ver.get("rejected_by_application_check", {}).get("passed"),
            "unrelated_all_unchanged": bool(runs) and all(r.get("unrelated_records_unchanged") for r in runs),
        })

    total_runs = sum(r["total_runs"] for r in rows)
    total_passed = sum(r["passed_runs"] for r in rows)
    write_rows = [r for r in rows if r["spec_risk"] == "write"]
    summary = {
        "application": "Kanboard",
        "workflows": rows,
        "totals": {
            "workflow_count": len(rows),
            "compile_succeeded": sum(1 for r in rows if r["compile_status"] == "succeeded"),
            "total_compile_attempts": sum(r["compile_attempts"] for r in rows),
            "total_compile_tokens": sum(r["compile_total_tokens"] for r in rows),
            "total_final_attempt_tokens": sum(r["compile_final_tokens"] for r in rows),
            "total_passed_runs": total_passed,
            "total_runs": total_runs,
            "overall_success_rate": round(total_passed / total_runs, 3) if total_runs else 0.0,
            "all_invalid_rejected": all(r["invalid_rejected_before_browser"] is True for r in rows),
            "all_rejected_by_app_verified": all(r["rejected_by_application_passed"] is True for r in write_rows),
            "all_unrelated_unchanged": all(r["unrelated_all_unchanged"] for r in rows),
        },
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def _git_head_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _write_evidence(evidence_dir: Path | None, filename: str, payload: Mapping[str, Any]) -> None:
    if evidence_dir is None:
        return
    evidence_dir.mkdir(parents=True, exist_ok=True)
    record = {"commit": _git_head_sha(), **dict(payload)}
    (evidence_dir / filename).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


async def _run_cli(args: argparse.Namespace) -> int:
    plan = load_plan(args.plan)
    base_url = validate_loopback_origin(args.kanboard_url)
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir: Path | None = args.evidence_dir
    wf_ids = tuple(args.workflows) if args.workflows else WORKFLOW_IDS

    if args.command == "seed":
        username, password = kanboard_credentials()
        res = await seed_kanboard(plan=plan, base_url=base_url, username=username, password=password)
        _write_evidence(evidence_dir, "seed.json", {"phase": "seed", "exit_code": 0, "result": res})
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "record":
        username, password = kanboard_credentials()
        results = []
        for wf_id in wf_ids:
            res = await record_demonstration(
                wf_id,
                plan=plan,
                base_url=base_url,
                username=username,
                password=password,
                output_dir=output_dir,
            )
            results.append(res)
            _write_evidence(evidence_dir, f"record_{wf_id}.json", {"phase": "record", "exit_code": 0, "result": res})
        print(json.dumps(results, indent=2))
        return 0

    if args.command == "compile":
        api_key = ""
        if args.openai_env and args.openai_env.exists():
            api_key = read_env(args.openai_env).get("OPENAI_API_KEY", "")
        if not api_key:
            api_key = os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise ValueError("OPENAI_API_KEY required via --openai-env or process environment")
        results = []
        for wf_id in wf_ids:
            res = await compile_demonstration(
                wf_id,
                output_dir=output_dir,
                model=args.model,
                api_key=api_key,
            )
            summary_row = {
                "workflow_id": wf_id,
                "status": res["status"],
                "duration_seconds": res["duration_seconds"],
                "usage": res["usage"],
                "usage_records": res["usage_records"],
                "warnings": res["warnings"],
                "error": res["error"],
            }
            results.append(summary_row)
            _write_evidence(evidence_dir, f"compile_{wf_id}.json", {"phase": "compile", "exit_code": 0, "result": summary_row})
        print(json.dumps(results, indent=2))
        return 0

    if args.command == "verify":
        username, password = kanboard_credentials()
        results = []
        for wf_id in wf_ids:
            res = await verify_workflow(
                wf_id,
                plan=plan,
                base_url=base_url,
                username=username,
                password=password,
                output_dir=output_dir,
            )
            results.append(res)
            _write_evidence(evidence_dir, f"verify_{wf_id}.json", {"phase": "verify", "exit_code": 0, "result": res})
        print(json.dumps(results, indent=2))
        return 0

    if args.command == "summarize":
        res = summarize_results(output_dir, wf_ids)
        _write_evidence(evidence_dir, "summary.json", {"phase": "summarize", "exit_code": 0, "result": res})
        print(json.dumps(res, indent=2))
        return 0

    raise ValueError(f"unknown command: {args.command}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Held-out Kanboard benchmark harness.")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OBSERVED_DIR)
    parser.add_argument("--evidence-dir", type=Path, default=None)
    parser.add_argument("--kanboard-url", default=DEFAULT_KANBOARD_URL)
    parser.add_argument("--openai-env", type=Path, default=None)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--workflows", nargs="+", choices=WORKFLOW_IDS, default=None)
    parser.add_argument("command", choices=("seed", "record", "compile", "verify", "summarize"))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
