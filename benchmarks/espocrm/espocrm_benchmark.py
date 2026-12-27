"""Browser driven EspoCRM Account update with native REST proof."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from workflowcapture.executor import execute
from workflowcapture.schema import Action, Condition, Parameter, Selector, Workflow

ACCOUNTS = (
    "Alder Ridge Labs", "Blue Fern Studio", "Cedar Quay Systems",
    "Dune Harbor Retail", "Elm Grove Materials", "Fox Meadow Works",
    "Granite Vale Supply",
)
FIELDS = ("name", "description", "phoneNumber", "emailAddress")
DEFAULT_BASE_URL = "http://127.0.0.1:18682"


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, separator, value = line.partition("=")
            if separator:
                values[key.strip()] = value
    return values


def values_for(account: str) -> dict[str, str]:
    index = ACCOUNTS.index(account) + 1
    return {
        "name": account,
        "description": f"Synthetic account {index}",
        "phoneNumber": f"+120255502{index:02d}",
        "emailAddress": f"account{index}@example.test",
    }


def project(record: Mapping[str, Any]) -> dict[str, Any]:
    return {field: record.get(field) for field in FIELDS}


def _selector(kind: str, value: str, role: str | None = None) -> Selector:
    return Selector(kind=kind, value=value, role=role)


def workflow(base: str) -> Workflow:
    """Return the reviewed generic runtime workflow for EspoCRM's Account form."""
    return Workflow(
        version="1", id="espocrm-account-update", name="Update a synthetic EspoCRM account",
        objective="Update the selected synthetic Account in the EspoCRM browser UI.",
        parameters={
            "login": Parameter(type="string", required=True),
            "password": Parameter(type="string", required=True),
            "account_url": Parameter(type="string", required=True),
            "description": Parameter(type="string", required=True),
            "phone": Parameter(type="string", required=True),
            "email": Parameter(type="string", required=True),
        },
        actions=[
            Action(id="open_login", kind="navigate", url=base),
            Action(id="fill_login", kind="fill", selectors=[_selector("label", "Username")], value="${login}"),
            Action(id="fill_password", kind="fill", selectors=[_selector("label", "Password")], value="${password}"),
            Action(id="submit_login", kind="click", selectors=[_selector("role", "Log in", "button")]),
            Action(id="open_account", kind="navigate", url="${account_url}"),
            Action(id="edit", kind="click", selectors=[_selector("role", "Edit", "button")]),
            Action(id="fill_description", kind="fill", selectors=[_selector("css", 'textarea.main-element[data-name="description"]')], value="${description}"),
            Action(id="fill_phone", kind="fill", selectors=[_selector("css", '[data-name="phoneNumber"] input[autocomplete="espo-phoneNumber"]')], value="${phone}"),
            Action(id="fill_email", kind="fill", selectors=[_selector("css", '[data-name="emailAddress"] input:visible')], value="${email}"),
            Action(id="save", kind="click", selectors=[_selector("role", "Save", "button")], side_effect=True,
                   evidence=["account_saved"]),
            Action(id="saved_email", kind="assert", condition=Condition(
                kind="text_equals", selectors=[_selector("text", "${email}")], value="${email}")),
        ],
        outputs=[], evidence=["account_saved"], risk="write", review_required=True,
    )


def verification_report(*, account: str, expected: Mapping[str, Any], before: Mapping[str, Any],
                        after: Mapping[str, Any], result: Any, duration_seconds: float) -> dict[str, Any]:
    return {
        "account": account,
        "status": result.status,
        "error": result.error,
        "expected": dict(expected),
        "before": dict(before),
        "after": dict(after),
        "changed": dict(before) != dict(after),
        "matches_expected": dict(after) == dict(expected),
        "runtime_events": len(result.events),
        "duration_seconds": round(duration_seconds, 3),
    }


async def verify(args: argparse.Namespace) -> dict[str, Any]:
    config = read_env(args.env_file)
    base = args.base_url.rstrip("/")
    expected = values_for(args.account)
    credentials = f"{config.get('ESPO_ADMIN_LOGIN', 'admin')}:{config['ESPO_ADMIN_PASSWORD']}".encode()
    started = time.monotonic()
    async with async_playwright() as playwright:
        api = await playwright.request.new_context(
            base_url=base,
            extra_http_headers={"Authorization": "Basic " + base64.b64encode(credentials).decode()},
            max_redirects=0,
        )
        try:
            login_response = await api.get("/api/v1/App/user")
            if not login_response.ok:
                raise RuntimeError(f"EspoCRM login failed with HTTP {login_response.status}")
            listing = await api.get("/api/v1/Account", params={"maxSize": 100})
            if not listing.ok:
                raise RuntimeError(f"EspoCRM account listing failed with HTTP {listing.status}")
            rows = (await listing.json())["list"]
            selected = next((row for row in rows if row.get("name") == args.account), None)
            if selected is None:
                raise RuntimeError(f"seeded account not found: {args.account}")
            record_id = selected["id"]
            before = project(selected)
            browser = await playwright.chromium.launch(headless=not args.headed)
            context = await browser.new_context()
            page = await context.new_page()
            page.set_default_timeout(args.timeout_ms)
            runtime = workflow(base)
            result = await execute(
                runtime,
                {"login": config.get("ESPO_ADMIN_LOGIN", "admin"),
                 "password": config["ESPO_ADMIN_PASSWORD"],
                 "account_url": f"{base}/#Account/view/{record_id}",
                 "description": expected["description"], "phone": expected["phoneNumber"],
                 "email": expected["emailAddress"]},
                page, allowed_origins={base}, allow_private_origins=True, approved=args.approved,
                evidence_dir=args.evidence_dir,
            )
            await context.close()
            await browser.close()
            after_response = await api.get(f"/api/v1/Account/{record_id}")
            if not after_response.ok:
                raise RuntimeError(f"EspoCRM account verification failed with HTTP {after_response.status}")
            after = project(await after_response.json())
            report = verification_report(account=args.account, expected=expected, before=before,
                                        after=after, result=result,
                                        duration_seconds=time.monotonic() - started)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            return report
        finally:
            await api.dispose()


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("verify", nargs="?", default="verify")
    root.add_argument("--base-url", default=DEFAULT_BASE_URL)
    root.add_argument("--env-file", type=Path, required=True)
    root.add_argument("--account", choices=ACCOUNTS, required=True)
    root.add_argument("--output-dir", type=Path, default=Path("benchmarks/espocrm/observed"))
    root.add_argument("--headed", action="store_true")
    root.add_argument("--approved", action="store_true")
    root.add_argument("--evidence-dir", type=Path)
    root.add_argument("--timeout-ms", type=int, default=10000)
    return root


async def main(args: argparse.Namespace) -> int:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.output = args.output_dir / "espocrm-verification.json"
    result = await verify(args)
    print(json.dumps(result, indent=2))
    return int(result["status"] != "succeeded" or not result["matches_expected"])


if __name__ == "__main__":
    parsed = parser().parse_args()
    origin = urlsplit(parsed.base_url)
    if origin.scheme != "http" or origin.hostname != "127.0.0.1" or origin.path not in ("", "/") or origin.query or origin.fragment:
        raise SystemExit("EspoCRM benchmark requires a loopback HTTP origin")
    raise SystemExit(asyncio.run(main(parsed)))
