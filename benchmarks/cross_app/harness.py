"""Reproducible cross-application evaluation harness for Dolibarr and EspoCRM.

Exercises the unmodified generic workflowcapture engine (Recorder,
OpenAICompatibleProvider + compile_recording, Workflow, execute) across
distinct read and write workflows on live Dolibarr and live EspoCRM, with
independent REST API verification and application-rejection checks.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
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

DEFAULT_DOLIBARR_URL = "http://127.0.0.1:18681"
DEFAULT_ESPOCRM_URL = "http://127.0.0.1:18682"
DEFAULT_MODEL = "gpt-4.1"
DEFAULT_RUN_TAG = "CA01"

WORKFLOW_IDS = (
    "dolibarr_create_customer",
    "dolibarr_update_customer",
    "dolibarr_create_product",
    "dolibarr_lookup_customer",
    "espocrm_create_account",
    "espocrm_update_account",
    "espocrm_create_contact",
    "espocrm_lookup_account",
)


@dataclass(frozen=True)
class WorkflowSpec:
    """Declarative metadata for one cross-app benchmark workflow."""

    id: str
    app: str
    risk: str
    entity: str
    title: str


SPECS: dict[str, WorkflowSpec] = {
    "dolibarr_create_customer": WorkflowSpec(
        id="dolibarr_create_customer",
        app="dolibarr",
        risk="write",
        entity="thirdparties",
        title="Dolibarr: Create customer",
    ),
    "dolibarr_update_customer": WorkflowSpec(
        id="dolibarr_update_customer",
        app="dolibarr",
        risk="write",
        entity="thirdparties",
        title="Dolibarr: Update customer contact",
    ),
    "dolibarr_create_product": WorkflowSpec(
        id="dolibarr_create_product",
        app="dolibarr",
        risk="write",
        entity="products",
        title="Dolibarr: Create product",
    ),
    "dolibarr_lookup_customer": WorkflowSpec(
        id="dolibarr_lookup_customer",
        app="dolibarr",
        risk="read",
        entity="thirdparties",
        title="Dolibarr: Look up customer",
    ),
    "espocrm_create_account": WorkflowSpec(
        id="espocrm_create_account",
        app="espocrm",
        risk="write",
        entity="Account",
        title="EspoCRM: Create account",
    ),
    "espocrm_update_account": WorkflowSpec(
        id="espocrm_update_account",
        app="espocrm",
        risk="write",
        entity="Account",
        title="EspoCRM: Update account",
    ),
    "espocrm_create_contact": WorkflowSpec(
        id="espocrm_create_contact",
        app="espocrm",
        risk="write",
        entity="Contact",
        title="EspoCRM: Create contact",
    ),
    "espocrm_lookup_account": WorkflowSpec(
        id="espocrm_lookup_account",
        app="espocrm",
        risk="read",
        entity="Account",
        title="EspoCRM: Look up account",
    ),
}

DOLIBARR_CUSTOMER_FIELDS = ("name", "address", "zip", "town", "phone", "email")
DOLIBARR_PRODUCT_FIELDS = ("ref", "label", "price")
ESPOCRM_ACCOUNT_FIELDS = ("name", "description", "phoneNumber", "emailAddress")
ESPOCRM_CONTACT_FIELDS = ("lastName", "emailAddress", "phoneNumber", "description")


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


def seed_record_names(app: str, run_tag: str) -> list[str]:
    """Return 6 deterministic synthetic names (index 0 for demo, 1..5 for runs)."""
    prefix = "CrossApp Doli Update" if app == "dolibarr" else "CrossApp Espo Update"
    return [f"{prefix} {run_tag} {index:02d}" for index in range(6)]


def baseline_update_values(app: str, name: str, index: int, run_tag: str = "") -> dict[str, str]:
    """Return initial baseline values before update runs so changes are observable."""
    tag_part = f"{run_tag.lower()}." if run_tag else ""
    if app == "dolibarr":
        return {
            "name": name,
            "address": f"{10 + index} Baseline Lane",
            "zip": f"1000{index}",
            "town": f"Baseline Town {index}",
            "phone": f"+1202555000{index}",
            "email": f"baseline.doli.{tag_part}{index}@example.test",
        }
    return {
        "name": name,
        "description": f"Baseline account {index}",
        "phoneNumber": f"+1202555100{index}",
        "emailAddress": f"baseline.espo.{tag_part}{index}@example.test",
    }


def demo_values(workflow_id: str, run_tag: str) -> dict[str, str]:
    """Return synthetic values used ONLY during the browser demonstration."""
    tag = run_tag.lower()
    if workflow_id == "dolibarr_create_customer":
        return {
            "name": f"CrossApp Doli Create {run_tag} Demo",
            "address": "100 Demo Plaza",
            "zip": "91000",
            "town": "Demo Harbor",
            "phone": "+12025550100",
            "email": f"demo.create.{tag}@example.test",
        }
    if workflow_id == "dolibarr_update_customer":
        name = seed_record_names("dolibarr", run_tag)[0]
        return {
            "name": name,
            "address": "101 Demo Update Way",
            "zip": "91001",
            "town": "Demo Update City",
            "phone": "+12025550101",
            "email": f"demo.update.{tag}@example.test",
        }
    if workflow_id == "dolibarr_create_product":
        return {
            "ref": f"CA-{run_tag}-DEMO",
            "label": f"CrossApp Demo Sensor {run_tag}",
            "price": "19.50",
        }
    if workflow_id == "dolibarr_lookup_customer":
        return {"name": seed_record_names("dolibarr", run_tag)[0]}
    if workflow_id == "espocrm_create_account":
        return {
            "name": f"CrossApp Espo Create {run_tag} Demo",
            "phoneNumber": "+12025550200",
            "emailAddress": f"demo.espo.create.{tag}@example.test",
            "description": f"Demo account creation {run_tag}",
        }
    if workflow_id == "espocrm_update_account":
        name = seed_record_names("espocrm", run_tag)[0]
        return {
            "name": name,
            "description": f"Demo updated account {run_tag}",
            "phoneNumber": "+12025550201",
            "emailAddress": f"demo.espo.update.{tag}@example.test",
        }
    if workflow_id == "espocrm_create_contact":
        return {
            "lastName": f"DemoContact_{run_tag}",
            "emailAddress": f"demo.contact.{tag}@example.test",
            "phoneNumber": "+12025550202",
            "description": f"Demo contact creation {run_tag}",
        }
    if workflow_id == "espocrm_lookup_account":
        return {"name": seed_record_names("espocrm", run_tag)[0]}
    raise ValueError(f"unknown workflow_id: {workflow_id}")


def execution_parameter_sets(workflow_id: str, run_tag: str) -> list[dict[str, str]]:
    """Return 5 distinct synthetic parameter sets disjoint from the demonstration."""
    tag = run_tag.lower()
    sets: list[dict[str, str]] = []
    for index in range(1, 6):
        if workflow_id == "dolibarr_create_customer":
            sets.append({
                "name": f"CrossApp Doli Create {run_tag} {index:02d}",
                "address": f"{200 + index} Eval Street",
                "zip": f"9200{index}",
                "town": f"Eval Harbor {index}",
                "phone": f"+1202555031{index}",
                "email": f"eval.doli.create.{tag}.{index}@example.test",
            })
        elif workflow_id == "dolibarr_update_customer":
            sets.append({
                "name": seed_record_names("dolibarr", run_tag)[index],
                "address": f"{300 + index} Updated Parkway",
                "zip": f"9300{index}",
                "town": f"Updated City {index}",
                "phone": f"+1202555032{index}",
                "email": f"eval.doli.update.{tag}.{index}@example.test",
            })
        elif workflow_id == "dolibarr_create_product":
            sets.append({
                "ref": f"CA-{run_tag}-P{index:02d}",
                "label": f"CrossApp Eval Module {run_tag} {index:02d}",
                "price": f"{25 + index * 5}.25",
            })
        elif workflow_id == "dolibarr_lookup_customer":
            sets.append({"name": seed_record_names("dolibarr", run_tag)[index]})
        elif workflow_id == "espocrm_create_account":
            sets.append({
                "name": f"CrossApp Espo Create {run_tag} {index:02d}",
                "phoneNumber": f"+1202555041{index}",
                "emailAddress": f"eval.espo.create.{tag}.{index}@example.test",
                "description": f"Eval account {run_tag} run {index}",
            })
        elif workflow_id == "espocrm_update_account":
            sets.append({
                "name": seed_record_names("espocrm", run_tag)[index],
                "description": f"Eval updated account {run_tag} run {index}",
                "phoneNumber": f"+1202555042{index}",
                "emailAddress": f"eval.espo.update.{tag}.{index}@example.test",
            })
        elif workflow_id == "espocrm_create_contact":
            sets.append({
                "lastName": f"EvalContact_{run_tag}_{index:02d}",
                "emailAddress": f"eval.contact.{tag}.{index}@example.test",
                "phoneNumber": f"+1202555043{index}",
                "description": f"Eval contact {run_tag} run {index}",
            })
        elif workflow_id == "espocrm_lookup_account":
            sets.append({"name": seed_record_names("espocrm", run_tag)[index]})
        else:
            raise ValueError(f"unknown workflow_id: {workflow_id}")
    return sets


def invalid_input_for(workflow: Workflow) -> dict[str, Any]:
    """Return an invalid input dict (missing required inputs or bad type)."""
    for name, param in workflow.parameters.items():
        if param.required:
            # Omit this required parameter to test pre-browser validation failure.
            return {k: "x" for k in workflow.parameters if k != name}
    return {"__unexpected_extra_parameter__": "invalid"}


def rejected_input_for(workflow_id: str, run_tag: str) -> dict[str, str]:
    """Return synthetic input accepted by schema validation but refused by the target application."""
    if workflow_id == "dolibarr_create_customer":
        return {
            "name": f"CrossApp Doli Reject {run_tag}",
            "address": "1 Reject Street",
            "zip": "99001",
            "town": "Reject City",
            "phone": "+12025550901",
            "email": "not-an-email",
        }
    if workflow_id == "dolibarr_update_customer":
        return {
            "name": seed_record_names("dolibarr", run_tag)[0],
            "address": "1 Reject Update Way",
            "zip": "99002",
            "town": "Reject Update City",
            "phone": "+12025550902",
            "email": "not-an-email",
        }
    if workflow_id == "dolibarr_create_product":
        return {
            "ref": "   ",
            "label": f"CrossApp Reject Product {run_tag}",
            "price": "15.00",
        }
    if workflow_id == "espocrm_create_account":
        return {
            "name": f"CrossApp Espo Reject {run_tag}",
            "phoneNumber": "+12025550903",
            "emailAddress": "not-an-email",
            "description": f"Reject account {run_tag}",
        }
    if workflow_id == "espocrm_update_account":
        return {
            "name": seed_record_names("espocrm", run_tag)[0],
            "description": f"Reject updated account {run_tag}",
            "phoneNumber": "+12025550904",
            "emailAddress": "not-an-email",
        }
    if workflow_id == "espocrm_create_contact":
        return {
            "lastName": f"RejectContact_{run_tag}",
            "emailAddress": "not-an-email",
            "phoneNumber": "+12025550905",
            "description": f"Reject contact {run_tag}",
        }
    raise ValueError(f"no rejected-by-application input defined for {workflow_id}")


def map_parameters(workflow: Workflow, values: Mapping[str, str]) -> dict[str, Any]:
    """Bind workflow parameter names generated by the compiler to concrete synthetic values."""
    mapped: dict[str, Any] = {}
    for param_name in workflow.parameters:
        value = _match_parameter_value(param_name, values)
        if value is None:
            raise KeyError(f"cannot map compiled parameter {param_name!r} from {sorted(values)}")
        mapped[param_name] = value
    return mapped


def _match_parameter_value(param_name: str, values: Mapping[str, str]) -> str | None:
    if param_name in values:
        return values[param_name]
    lowered = param_name.lower()
    if "ref" in lowered or "sku" in lowered or "code" in lowered:
        if "zip" in lowered or "postal" in lowered:
            return values.get("zip")
        if "ref" in values:
            return values["ref"]
    if "zip" in lowered or "postal" in lowered:
        return values.get("zip")
    if "town" in lowered or "city" in lowered:
        return values.get("town")
    if "address" in lowered and "email" not in lowered:
        return values.get("address")
    if "email" in lowered:
        return values.get("email") or values.get("emailAddress")
    if "phone" in lowered:
        return values.get("phone") or values.get("phoneNumber")
    if "last" in lowered and "lastName" in values:
        return values["lastName"]
    if "desc" in lowered or "note" in lowered:
        return values.get("description")
    if "label" in lowered or "title" in lowered:
        return values.get("label") or values.get("name")
    if "price" in lowered:
        return values.get("price")
    if "name" in lowered or lowered in {"customer", "company", "account", "third_party", "query", "search", "contact"}:
        return values.get("name") or values.get("lastName") or values.get("label")
    return None


def project_record(workflow_id: str, record: Mapping[str, Any]) -> dict[str, Any]:
    """Extract only deterministic domain fields for independent REST verification."""
    spec = SPECS[workflow_id]
    if spec.app == "dolibarr" and spec.entity == "thirdparties":
        return {field: record.get(field) for field in DOLIBARR_CUSTOMER_FIELDS}
    if spec.app == "dolibarr" and spec.entity == "products":
        out = {field: record.get(field) for field in DOLIBARR_PRODUCT_FIELDS}
        if out.get("price") is not None:
            try:
                out["price"] = f"{float(out['price']):.2f}"
            except (TypeError, ValueError):
                pass
        return out
    if spec.app == "espocrm" and spec.entity == "Account":
        return {field: record.get(field) for field in ESPOCRM_ACCOUNT_FIELDS}
    if spec.app == "espocrm" and spec.entity == "Contact":
        return {field: record.get(field) for field in ESPOCRM_CONTACT_FIELDS}
    raise ValueError(f"unsupported entity for {workflow_id}")


def record_key(workflow_id: str, record: Mapping[str, Any]) -> str:
    """Return the stable business identifier key for snapshot diffing."""
    spec = SPECS[workflow_id]
    if spec.app == "dolibarr" and spec.entity == "products":
        return str(record.get("ref", ""))
    if spec.app == "espocrm" and spec.entity == "Contact":
        return str(record.get("lastName", "") or record.get("name", ""))
    return str(record.get("name", ""))


def normalize_expected(workflow_id: str, values: Mapping[str, str]) -> dict[str, Any]:
    """Normalize synthetic expected values to match REST projection format."""
    projected = project_record(workflow_id, values)
    return {k: ("" if v is None else v) if isinstance(v, str) else v for k, v in projected.items()}


def compare_snapshots(
    workflow_id: str,
    before: Mapping[str, dict[str, Any]],
    after: Mapping[str, dict[str, Any]],
    target_key: str,
    expected: Mapping[str, Any],
) -> dict[str, Any]:
    """Independently verify target state and confirm unrelated records are unchanged."""
    spec = SPECS[workflow_id]
    if spec.risk == "read":
        unrelated_diffs = [
            k for k in before.keys() | after.keys() if before.get(k) != after.get(k)
        ]
        unrelated_unchanged = not unrelated_diffs
        target_after = after.get(target_key)
        matches_expected = target_after is not None and target_after.get("name") == expected.get("name")
        changed = dict(before) != dict(after)
    elif workflow_id in {"dolibarr_create_customer", "dolibarr_create_product", "espocrm_create_account", "espocrm_create_contact"}:
        unrelated_diffs = [k for k in before if before.get(k) != after.get(k)]
        unrelated_unchanged = not unrelated_diffs
        target_after = after.get(target_key)
        matches_expected = target_after == dict(expected)
        changed = target_key not in before and target_key in after
    else:
        unrelated_diffs = [
            k for k in before.keys() | after.keys() if k != target_key and before.get(k) != after.get(k)
        ]
        unrelated_unchanged = not unrelated_diffs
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
        "unrelated_records_unchanged": unrelated_unchanged,
        "unrelated_diffs": unrelated_diffs,
    }


async def _login_dolibarr(page: Any, base_url: str, config: Mapping[str, str]) -> None:
    await page.goto(base_url)
    await page.locator("#username").fill(config["DOLI_ADMIN_LOGIN"])
    await page.locator("#password").fill(config["DOLI_ADMIN_PASSWORD"])
    await page.locator('button[type="submit"],input[type="submit"]').first.click()
    await page.locator("#username").wait_for(state="hidden")


async def _login_espocrm(page: Any, base_url: str, config: Mapping[str, str]) -> None:
    await page.goto(base_url)
    await page.get_by_label("Username").fill(config.get("ESPO_ADMIN_LOGIN", "admin"))
    await page.get_by_label("Password").fill(config["ESPO_ADMIN_PASSWORD"])
    await page.get_by_role("button", name="Log in").click()
    await page.get_by_role("button", name="Log in").wait_for(state="hidden")
    await page.wait_for_selector(".navbar-right")


def _doli_api_key(api_key_file: Path | None) -> str:
    if api_key_file and api_key_file.exists():
        return api_key_file.read_text(encoding="utf-8").strip()
    value = os.environ.get("DOLIBARR_API_KEY", "")
    if not value:
        raise ValueError("Dolibarr API key required via --dolibarr-api-key-file or DOLIBARR_API_KEY")
    return value


def _espo_auth_headers(config: Mapping[str, str]) -> dict[str, str]:
    user = config.get("ESPO_ADMIN_LOGIN", "admin")
    pw = config["ESPO_ADMIN_PASSWORD"]
    token = base64.b64encode(f"{user}:{pw}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


async def fetch_snapshot(
    playwright: Any,
    workflow_id: str,
    *,
    dolibarr_url: str,
    espocrm_url: str,
    dolibarr_key: str,
    espo_config: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """Independently read entity state via the application's native REST API."""
    spec = SPECS[workflow_id]
    if spec.app == "dolibarr":
        api = await playwright.request.new_context(
            base_url=dolibarr_url,
            extra_http_headers={"DOLAPIKEY": dolibarr_key},
            max_redirects=0,
        )
        try:
            resp = await api.get(f"/api/index.php/{spec.entity}", params={"limit": 250})
            if resp.status == 404:
                return {}
            if not resp.ok:
                raise RuntimeError(f"Dolibarr REST GET {spec.entity} failed with HTTP {resp.status}")
            rows = await resp.json()
            return {record_key(workflow_id, row): project_record(workflow_id, row) for row in rows}
        finally:
            await api.dispose()

    api = await playwright.request.new_context(
        base_url=espocrm_url,
        extra_http_headers=_espo_auth_headers(espo_config),
        max_redirects=0,
    )
    try:
        resp = await api.get(f"/api/v1/{spec.entity}", params={"maxSize": 200})
        if not resp.ok:
            raise RuntimeError(f"EspoCRM REST GET {spec.entity} failed with HTTP {resp.status}")
        rows = (await resp.json()).get("list", [])
        return {record_key(workflow_id, row): project_record(workflow_id, row) for row in rows}
    finally:
        await api.dispose()


async def seed_and_reset(
    *,
    dolibarr_url: str,
    espocrm_url: str,
    doli_config: Mapping[str, str],
    doli_key: str,
    espo_config: Mapping[str, str],
    run_tag: str,
) -> dict[str, Any]:
    """Ensure 6 synthetic update/lookup records exist and are at baseline state for each app."""
    seeded: dict[str, Any] = {"dolibarr": {}, "espocrm": {}}
    async with async_playwright() as playwright:
        doli_api = await playwright.request.new_context(
            base_url=dolibarr_url,
            extra_http_headers={"DOLAPIKEY": doli_key},
            max_redirects=0,
        )
        try:
            resp = await doli_api.get("/api/index.php/thirdparties", params={"limit": 250})
            existing = {row["name"]: int(row["id"]) for row in (await resp.json())} if resp.ok else {}
            for idx, name in enumerate(seed_record_names("dolibarr", run_tag)):
                vals = baseline_update_values("dolibarr", name, idx, run_tag)
                if name not in existing:
                    r = await doli_api.post(
                        "/api/index.php/thirdparties",
                        data={**vals, "client": 1, "code_client": "auto"},
                    )
                    if not r.ok:
                        raise RuntimeError(f"Dolibarr seed POST failed with HTTP {r.status}")
                    existing[name] = int(await r.json())
                else:
                    r = await doli_api.put(f"/api/index.php/thirdparties/{existing[name]}", data=vals)
                    if not r.ok:
                        raise RuntimeError(f"Dolibarr seed PUT failed with HTTP {r.status}")
                seeded["dolibarr"][name] = existing[name]
        finally:
            await doli_api.dispose()

        espo_api = await playwright.request.new_context(
            base_url=espocrm_url,
            extra_http_headers=_espo_auth_headers(espo_config),
            max_redirects=0,
        )
        try:
            resp = await espo_api.get("/api/v1/Account", params={"maxSize": 200})
            if not resp.ok:
                raise RuntimeError(f"EspoCRM Account listing failed with HTTP {resp.status}")
            existing_espo = {row["name"]: row["id"] for row in (await resp.json()).get("list", [])}
            for idx, name in enumerate(seed_record_names("espocrm", run_tag)):
                vals = baseline_update_values("espocrm", name, idx, run_tag)
                if name not in existing_espo:
                    r = await espo_api.post("/api/v1/Account", data=vals)
                    if not r.ok:
                        raise RuntimeError(f"EspoCRM seed POST failed with HTTP {r.status}")
                    existing_espo[name] = (await r.json())["id"]
                else:
                    r = await espo_api.put(f"/api/v1/Account/{existing_espo[name]}", data=vals)
                    if not r.ok:
                        raise RuntimeError(f"EspoCRM seed PUT failed with HTTP {r.status}")
                seeded["espocrm"][name] = existing_espo[name]
        finally:
            await espo_api.dispose()
    return seeded


async def record_demonstration(
    workflow_id: str,
    *,
    dolibarr_url: str,
    espocrm_url: str,
    doli_config: Mapping[str, str],
    espo_config: Mapping[str, str],
    run_tag: str,
    output_dir: Path,
    timeout_ms: int = 10_000,
) -> dict[str, Any]:
    """Record a genuine browser demonstration using workflowcapture.recorder.Recorder."""
    spec = SPECS[workflow_id]
    values = demo_values(workflow_id, run_tag)
    base = dolibarr_url if spec.app == "dolibarr" else espocrm_url
    started = time.monotonic()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(viewport={"width": 1440, "height": 1000})
            auth_page = await context.new_page()
            auth_page.set_default_timeout(timeout_ms)
            if spec.app == "dolibarr":
                await _login_dolibarr(auth_page, base, doli_config)
            else:
                await _login_espocrm(auth_page, base, espo_config)

            recorder = Recorder({base}, allow_private_origins=True)
            await recorder.start(context)
            page = await context.new_page()
            page.set_default_timeout(timeout_ms)

            if workflow_id == "dolibarr_create_customer":
                await page.goto(base + "/societe/card.php?action=create&type=c")
                await page.locator("#name").fill(values["name"])
                await page.locator("#address").fill(values["address"])
                await page.locator("#zipcode").fill(values["zip"])
                await page.locator("#town").fill(values["town"])
                await page.locator("#phone").fill(values["phone"])
                await page.locator("#email").fill(values["email"])
                await page.locator('input[name="save"]').click()
                await page.locator('input[name="save"]').wait_for(state="hidden")
                await page.get_by_text(values["email"], exact=False).first.wait_for()
            elif workflow_id == "dolibarr_update_customer":
                await page.goto(base + "/societe/list.php")
                await page.locator('input[name="search_nom"]').fill(values["name"])
                await page.locator('[name="button_search_x"]').click()
                await page.locator("a[href*='/societe/card.php']").filter(has_text=values["name"]).click()
                await page.get_by_text("Modify", exact=True).click()
                await page.locator("#address").fill(values["address"])
                await page.locator("#zipcode").fill(values["zip"])
                await page.locator("#town").fill(values["town"])
                await page.locator("#phone").fill(values["phone"])
                await page.locator("#email").fill(values["email"])
                await page.locator('input[name="save"]').click()
                await page.locator('input[name="save"]').wait_for(state="hidden")
                await page.get_by_text(values["email"], exact=False).first.wait_for()
            elif workflow_id == "dolibarr_create_product":
                await page.goto(base + "/product/card.php?action=create&type=0")
                await page.locator("#ref").fill(values["ref"])
                await page.locator("#label").fill(values["label"])
                await page.locator('input[name="price"]').fill(values["price"])
                await page.locator('input[name="add"]').click()
                await page.locator('input[name="add"]').wait_for(state="hidden")
                await page.get_by_text(values["label"], exact=False).first.wait_for()
            elif workflow_id == "dolibarr_lookup_customer":
                await page.goto(base + "/societe/list.php")
                await page.locator('input[name="search_nom"]').fill(values["name"])
                await page.locator('[name="button_search_x"]').click()
                await page.locator("a[href*='/societe/card.php']").filter(has_text=values["name"]).click()
                await page.get_by_text(values["name"], exact=False).first.wait_for()
            elif workflow_id == "espocrm_create_account":
                await page.goto(base)
                await page.locator('a[href="#Account"]').click()
                await page.locator('a[data-action="create"]').wait_for(state="visible")
                await page.locator('a[data-action="create"]').click()
                await page.locator('[data-name="name"] input.main-element').wait_for(state="visible")
                await page.locator('[data-name="name"] input.main-element').fill(values["name"])
                await page.locator('[data-name="phoneNumber"] input.phone-number').fill(values["phoneNumber"])
                await page.locator('[data-name="emailAddress"] input.email-address').fill(values["emailAddress"])
                await page.locator('textarea.main-element[data-name="description"]').fill(values["description"])
                await page.get_by_role("button", name="Save", exact=True).click()
                await page.get_by_role("button", name="Edit", exact=True).wait_for(state="visible")
            elif workflow_id == "espocrm_update_account":
                await page.goto(base)
                await page.locator('a[href="#Account"]').click()
                await page.locator("input.text-filter").wait_for(state="visible")
                await page.locator("input.text-filter").fill(values["name"])
                await page.locator("button.search").click()
                await page.get_by_role("link", name=values["name"], exact=True).click()
                await page.get_by_role("button", name="Edit", exact=True).wait_for(state="visible")
                await page.get_by_role("button", name="Edit", exact=True).click()
                await page.locator('textarea.main-element[data-name="description"]').wait_for(state="visible")
                await page.locator('textarea.main-element[data-name="description"]').fill(values["description"])
                await page.locator('[data-name="phoneNumber"] input.phone-number').fill(values["phoneNumber"])
                await page.locator('[data-name="emailAddress"] input.email-address').fill(values["emailAddress"])
                await page.get_by_role("button", name="Save", exact=True).click()
                await page.get_by_role("button", name="Edit", exact=True).wait_for(state="visible")
                # The save keeps the same URL; stay until the recorder has seen the stored values displayed.
                await page.locator('[data-name="emailAddress"]').get_by_text(values["emailAddress"]).wait_for()
                await page.wait_for_timeout(500)
            elif workflow_id == "espocrm_create_contact":
                await page.goto(base)
                await page.locator('a[href="#Contact"]').click()
                await page.locator('a[data-action="create"]').wait_for(state="visible")
                await page.locator('a[data-action="create"]').click()
                await page.locator('input[data-name="lastName"]').wait_for(state="visible")
                await page.locator('input[data-name="lastName"]').fill(values["lastName"])
                await page.locator('[data-name="emailAddress"] input.email-address').fill(values["emailAddress"])
                await page.locator('[data-name="phoneNumber"] input.phone-number').fill(values["phoneNumber"])
                await page.locator('textarea.main-element[data-name="description"]').fill(values["description"])
                await page.get_by_role("button", name="Save", exact=True).click()
                await page.get_by_role("button", name="Edit", exact=True).wait_for(state="visible")
            elif workflow_id == "espocrm_lookup_account":
                await page.goto(base)
                await page.locator('a[href="#Account"]').click()
                await page.locator("input.text-filter").wait_for(state="visible")
                await page.locator("input.text-filter").fill(values["name"])
                await page.locator("button.search").click()
                await page.get_by_role("link", name=values["name"], exact=True).click()
                await page.get_by_role("button", name="Edit", exact=True).wait_for(state="visible")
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
    """Compile a recorded demonstration using the product OpenAICompatibleProvider."""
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
    dolibarr_url: str,
    espocrm_url: str,
    doli_config: Mapping[str, str],
    doli_key: str,
    espo_config: Mapping[str, str],
    run_tag: str,
    output_dir: Path,
    timeout_ms: int = 10_000,
) -> dict[str, Any]:
    """Run 5 unseen parameter sets + invalid input + unapproved write + rejected-by-app checks with REST proof."""
    spec = SPECS[workflow_id]
    base = dolibarr_url if spec.app == "dolibarr" else espocrm_url
    wf_dir = output_dir / workflow_id
    compiled_data = json.loads((wf_dir / "compiled.json").read_text(encoding="utf-8"))
    workflow = Workflow.model_validate(compiled_data["workflow"])

    param_sets = execution_parameter_sets(workflow_id, run_tag)
    demo = demo_values(workflow_id, run_tag)
    for item in param_sets:
        if item == demo:
            raise AssertionError(f"execution parameter set collided with demo for {workflow_id}")

    run_reports: list[dict[str, Any]] = []
    async with async_playwright() as playwright:
        # 1. Invalid input rejection check (must reject before ANY browser activity).
        before_invalid = await fetch_snapshot(
            playwright, workflow_id,
            dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
            dolibarr_key=doli_key, espo_config=espo_config,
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
                allowed_origins={base}, allow_private_origins=True,
                approved=(workflow.risk == "write"),
            )
            invalid_dur = round(time.monotonic() - t0, 3)
            stayed_blank = page.url == "about:blank"
            await ctx.close()
        finally:
            await browser.close()
        after_invalid = await fetch_snapshot(
            playwright, workflow_id,
            dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
            dolibarr_key=doli_key, espo_config=espo_config,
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

        # 2. Unapproved write refusal check (for write workflows).
        if workflow.risk == "write":
            valid_inputs = map_parameters(workflow, param_sets[0])
            before_unapproved = await fetch_snapshot(
                playwright, workflow_id,
                dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
                dolibarr_key=doli_key, espo_config=espo_config,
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
                    allowed_origins={base}, allow_private_origins=True,
                    approved=False,
                )
                unapproved_dur = round(time.monotonic() - t0, 3)
                stayed_blank = page.url == "about:blank"
                await ctx.close()
            finally:
                await browser.close()
            after_unapproved = await fetch_snapshot(
                playwright, workflow_id,
                dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
                dolibarr_key=doli_key, espo_config=espo_config,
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
        else:
            unapproved_check = {
                "applicable": False,
                "note": "Read workflow executes with approved=False",
                "refused_before_browser_activity": None,
            }

        # 3. Rejected-by-application check (for write workflows).
        if spec.risk == "write":
            rejected_inputs = map_parameters(workflow, rejected_input_for(workflow_id, run_tag))
            before_rejected = await fetch_snapshot(
                playwright, workflow_id,
                dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
                dolibarr_key=doli_key, espo_config=espo_config,
            )
            browser = await playwright.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
                page = await ctx.new_page()
                page.set_default_timeout(timeout_ms)
                if spec.app == "dolibarr":
                    await _login_dolibarr(page, base, doli_config)
                else:
                    await _login_espocrm(page, base, espo_config)
                t0 = time.monotonic()
                rejected_res = await execute(
                    workflow,
                    rejected_inputs,
                    page,
                    allowed_origins={base}, allow_private_origins=True,
                    approved=True,
                )
                rejected_dur = round(time.monotonic() - t0, 3)
                final_url = page.url
                await ctx.close()
            finally:
                await browser.close()
            after_rejected = await fetch_snapshot(
                playwright, workflow_id,
                dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
                dolibarr_key=doli_key, espo_config=espo_config,
            )
            rest_unchanged = before_rejected == after_rejected
            did_not_report_success = rejected_res.status != "succeeded"
            rejected_check: dict[str, Any] = {
                "applicable": True,
                "inputs": rejected_inputs,
                "status": rejected_res.status,
                "error": rejected_res.error,
                "final_url": final_url,
                "rest_unchanged": rest_unchanged,
                "did_not_report_success": did_not_report_success,
                "passed": rest_unchanged and did_not_report_success,
                "duration_seconds": rejected_dur,
            }
        else:
            rejected_check = {
                "applicable": False,
                "note": "Read workflow has no write rejection case",
                "passed": None,
            }

        # 4. Execute 5 distinct unseen parameter sets one browser at a time.
        for run_index, values in enumerate(param_sets, 1):
            inputs = map_parameters(workflow, values)
            expected = normalize_expected(workflow_id, values)
            target_key = record_key(workflow_id, expected)
            before = await fetch_snapshot(
                playwright, workflow_id,
                dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
                dolibarr_key=doli_key, espo_config=espo_config,
            )
            browser = await playwright.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
                page = await ctx.new_page()
                page.set_default_timeout(timeout_ms)
                if spec.app == "dolibarr":
                    await _login_dolibarr(page, base, doli_config)
                else:
                    await _login_espocrm(page, base, espo_config)
                t0 = time.monotonic()
                res = await execute(
                    workflow,
                    inputs,
                    page,
                    allowed_origins={base}, allow_private_origins=True,
                    approved=(workflow.risk == "write"),
                )
                duration = round(time.monotonic() - t0, 3)
                await ctx.close()
            finally:
                await browser.close()

            after = await fetch_snapshot(
                playwright, workflow_id,
                dolibarr_url=dolibarr_url, espocrm_url=espocrm_url,
                dolibarr_key=doli_key, espo_config=espo_config,
            )
            diff = compare_snapshots(workflow_id, before, after, target_key, expected)
            passed = (
                res.status == "succeeded"
                and diff["matches_expected"]
                and diff["unrelated_records_unchanged"]
                and (spec.risk == "read" or diff["changed"])
            )
            run_reports.append({
                "run": run_index,
                "inputs": inputs,
                "executor_status": res.status,
                "executor_error": res.error,
                "outputs": res.outputs,
                "events_count": len(res.events),
                "duration_seconds": duration,
                "passed": passed,
                **diff,
            })

    passed_runs = sum(1 for r in run_reports if r["passed"])
    report = {
        "workflow_id": workflow_id,
        "app": spec.app,
        "risk": spec.risk,
        "title": spec.title,
        "passed_runs": passed_runs,
        "total_runs": len(run_reports),
        "success_rate": round(passed_runs / len(run_reports), 3),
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
        usage = comp.get("usage") or {}
        usage_records = comp.get("usage_records") or ([usage] if usage else [])
        total_tokens = sum(int(u.get("total_tokens", 0) or 0) for u in usage_records)
        prompt_tokens = sum(int(u.get("prompt_tokens", 0) or 0) for u in usage_records)
        completion_tokens = sum(int(u.get("completion_tokens", 0) or 0) for u in usage_records)
        durations = [r["duration_seconds"] for r in ver["runs"]]
        wf_obj = comp.get("workflow") or {}
        postconditions = wf_obj.get("postconditions") or []
        rej = ver.get("rejected_by_application_check") or {}
        rows.append({
            "workflow_id": workflow_id,
            "app": SPECS[workflow_id].app,
            "risk": SPECS[workflow_id].risk,
            "compiled_risk": wf_obj.get("risk"),
            "recorded_events": len(rec.get("events", [])),
            "compile_status": comp["status"],
            "compile_model": comp.get("model"),
            "compile_attempts": len(usage_records),
            "compile_duration_seconds": comp.get("duration_seconds"),
            "compile_tokens": total_tokens,
            "final_attempt_tokens": usage.get("total_tokens"),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "has_url_template_postcondition": any(
                isinstance(c, Mapping) and c.get("kind") == "url_template" for c in postconditions
            ),
            "warnings": comp.get("warnings") or [],
            "passed_runs": ver["passed_runs"],
            "total_runs": ver["total_runs"],
            "success_rate": ver["success_rate"],
            "mean_exec_duration_seconds": round(sum(durations) / len(durations), 3) if durations else None,
            "invalid_rejected": ver["invalid_input_check"]["rejected_before_browser_activity"],
            "unapproved_refused": ver["unapproved_write_check"]["refused_before_browser_activity"],
            "rejected_by_app_passed": rej.get("passed"),
            "rejected_by_app_status": rej.get("status"),
            "rejected_by_app_error": rej.get("error"),
            "unrelated_all_unchanged": all(r["unrelated_records_unchanged"] for r in ver["runs"]),
            "failures": [
                {"run": r["run"], "status": r.get("executor_status"), "error": r["executor_error"]}
                for r in ver["runs"]
                if not r["passed"]
            ],
        })
    summary = {
        "workflows": rows,
        "totals": {
            "workflow_count": len(rows),
            "compile_succeeded": sum(1 for r in rows if r["compile_status"] == "succeeded"),
            "total_compile_attempts": sum(r["compile_attempts"] for r in rows),
            "total_compile_tokens": sum(r["compile_tokens"] or 0 for r in rows),
            "total_final_attempt_tokens": sum(r["final_attempt_tokens"] or 0 for r in rows),
            "total_passed_runs": sum(r["passed_runs"] for r in rows),
            "total_runs": sum(r["total_runs"] for r in rows),
            "all_invalid_rejected": all(r["invalid_rejected"] for r in rows),
            "all_unapproved_refused": all(
                r["unapproved_refused"] is True for r in rows if r["risk"] == "write"
            ),
            "all_rejected_by_app_verified": all(
                r["rejected_by_app_passed"] is True for r in rows if r["risk"] == "write"
            ),
            "all_unrelated_unchanged": all(r["unrelated_all_unchanged"] for r in rows),
        },
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--dolibarr-url", default=DEFAULT_DOLIBARR_URL)
    root.add_argument("--espocrm-url", default=DEFAULT_ESPOCRM_URL)
    root.add_argument("--dolibarr-env", type=Path, required=True)
    root.add_argument("--dolibarr-api-key-file", type=Path)
    root.add_argument("--espocrm-env", type=Path, required=True)
    root.add_argument("--openai-env", type=Path)
    root.add_argument("--output-dir", type=Path, default=Path("benchmarks/cross_app/observed"))
    root.add_argument("--run-tag", default=DEFAULT_RUN_TAG)
    root.add_argument("--model", default=DEFAULT_MODEL)
    root.add_argument("--workflow", choices=WORKFLOW_IDS)

    sub = root.add_subparsers(dest="command", required=True)
    sub.add_parser("seed")
    sub.add_parser("record")
    sub.add_parser("compile")
    sub.add_parser("verify")
    sub.add_parser("summarize")
    return root


def _selected(args: argparse.Namespace) -> tuple[str, ...]:
    if args.workflow:
        return (args.workflow,)
    return WORKFLOW_IDS


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    doli_url = validate_loopback_origin(args.dolibarr_url)
    espo_url = validate_loopback_origin(args.espocrm_url)
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,16}", args.run_tag):
        raise SystemExit("--run-tag must be 2-16 alphanumeric/underscore/dash characters")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    doli_cfg = read_env(args.dolibarr_env)
    espo_cfg = read_env(args.espocrm_env)
    doli_key = _doli_api_key(args.dolibarr_api_key_file)

    if args.command == "seed":
        res = asyncio.run(seed_and_reset(
            dolibarr_url=doli_url, espocrm_url=espo_url,
            doli_config=doli_cfg, doli_key=doli_key, espo_config=espo_cfg,
            run_tag=args.run_tag,
        ))
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "record":
        results = []
        for wf_id in _selected(args):
            results.append(asyncio.run(record_demonstration(
                wf_id, dolibarr_url=doli_url, espocrm_url=espo_url,
                doli_config=doli_cfg, espo_config=espo_cfg,
                run_tag=args.run_tag, output_dir=args.output_dir,
            )))
        print(json.dumps(results, indent=2))
        return 0

    if args.command == "compile":
        api_key = ""
        if args.openai_env and args.openai_env.exists():
            api_key = read_env(args.openai_env).get("OPENAI_API_KEY", "")
        if not api_key:
            api_key = os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise SystemExit("OPENAI_API_KEY required via --openai-env or environment")
        results = []
        for wf_id in _selected(args):
            results.append(asyncio.run(compile_demonstration(
                wf_id, output_dir=args.output_dir, model=args.model,
                api_key=api_key,
            )))
        print(json.dumps([
            {k: v for k, v in r.items() if k != "workflow"}
            for r in results
        ], indent=2))
        return int(any(r["status"] != "succeeded" for r in results))

    if args.command == "verify":
        results = []
        for wf_id in _selected(args):
            results.append(asyncio.run(verify_workflow(
                wf_id, dolibarr_url=doli_url, espocrm_url=espo_url,
                doli_config=doli_cfg, doli_key=doli_key, espo_config=espo_cfg,
                run_tag=args.run_tag, output_dir=args.output_dir,
            )))
        print(json.dumps([
            {
                "workflow_id": r["workflow_id"],
                "passed_runs": r["passed_runs"],
                "total_runs": r["total_runs"],
                "invalid_rejected": r["invalid_input_check"]["rejected_before_browser_activity"],
                "unapproved_refused": r["unapproved_write_check"]["refused_before_browser_activity"],
                "rejected_by_app_passed": r["rejected_by_application_check"]["passed"],
            }
            for r in results
        ], indent=2))
        return int(any(
            r["passed_runs"] != r["total_runs"]
            or not r["invalid_input_check"]["rejected_before_browser_activity"]
            or (r["risk"] == "write" and not r["unapproved_write_check"]["refused_before_browser_activity"])
            or (r["risk"] == "write" and not r["rejected_by_application_check"]["passed"])
            for r in results
        ))

    if args.command == "summarize":
        summary = summarize_results(args.output_dir, _selected(args))
        print(json.dumps(summary["totals"], indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
