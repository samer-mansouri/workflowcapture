from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from workflowcapture.executor import execute
from workflowcapture.recovery import RepairProposal, ReplayLedger
from workflowcapture.schema import Action, Workflow


class _Handler(BaseHTTPRequestHandler):
    requests: list[str] = []

    def do_GET(self):  # noqa: N802
        self.requests.append(self.path)
        body = b'''<!doctype html><html><body>
        <label for="name">Name</label><input id="name">
        <button id="save" type="button">Save</button>
        <div id="output"></div><div id="status">ready</div>
        <script>save.onclick=()=>{ output.textContent='Hello '+document.getElementById('name').value; document.getElementById('status').textContent='saved'; setTimeout(()=>{document.getElementById('status').textContent='verified'}, 120); };</script>
        </body></html>'''
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def _server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", server
    finally:
        server.shutdown()
        thread.join()


@pytest.fixture
def loopback():
    yield from _server()


def _workflow(base: str) -> Workflow:
    return Workflow.model_validate({
        "version": "1", "id": "demo", "name": "demo", "objective": "save a name",
        "parameters": {"name": {"type": "string", "required": True, "min_length": 2}},
        "outputs": ["message"], "risk": "write", "review_required": True,
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "fill", "kind": "fill", "selectors": [{"kind": "label", "value": "Name"}], "value": "${name}"},
            {"id": "click", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True, "evidence": ["screenshot"]},
            {"id": "read", "kind": "read_text", "selectors": [{"kind": "css", "value": "#output"}], "output": "message"},
        ],
    })


def test_real_browser_order_outputs_side_effects_and_evidence(loopback, tmp_path: Path):
    base, _server_obj = loopback

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            result = await execute(_workflow(base), {"name": "Ada"}, page,
                                   allowed_origins={base}, approved=True, evidence_dir=tmp_path)
            await browser.close()
            return result

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.outputs == {"message": "Hello Ada"}
    assert [event["action_id"] for event in result.events if event.get("status") == "succeeded"] == ["go", "fill", "click", "read"]
    assert (tmp_path / "click.png").exists()
    assert json.loads((tmp_path / "click.json").read_text())[-1]["status"] == "succeeded"


def test_inputs_are_validated_before_browser_work(loopback):
    base, _server_obj = loopback
    workflow = _workflow(base)

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            result = await execute(workflow, {}, page, allowed_origins={base}, approved=True)
            current_url = page.url
            await browser.close()
            return result, current_url

    result, current_url = asyncio.run(run())
    assert result.status == "failed"
    assert "missing required input" in result.error
    assert current_url == "about:blank"


def test_exact_origin_restriction_and_strict_selector_failure(loopback):
    base, _server_obj = loopback
    workflow = Workflow.model_validate({
        "version": "1", "id": "restricted", "name": "restricted", "objective": "test", "risk": "read", "review_required": False,
        "actions": [{"id": "go", "kind": "navigate", "url": base + "/other"},
                    {"id": "bad", "kind": "read_text", "selectors": [{"kind": "text", "value": "missing"}], "output": "value"}],
    })

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            result = await execute(workflow, {}, page, allowed_origins={base + "/not-an-origin"})
            await browser.close()
            return result

    result = asyncio.run(run())
    assert result.status == "failed"
    assert "origin" in result.error or "navigation" in result.error


def test_side_effect_is_not_retried(loopback):
    base, _server_obj = loopback
    workflow = Workflow.model_validate({
        "version": "1", "id": "once", "name": "once", "objective": "test", "risk": "write", "review_required": True,
        "actions": [{"id": "go", "kind": "navigate", "url": base},
                    {"id": "click", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True, "retries": 0}],
    })

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            result = await execute(workflow, {}, page, allowed_origins={base}, approved=True)
            await browser.close()
            return result

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert len([e for e in result.events if e.get("action_id") == "click" and e.get("status") == "started"]) == 1


def test_false_branch_and_parameterized_text_selector(loopback):
    base, _ = loopback
    workflow = Workflow.model_validate({
        "version": "1", "id": "branch_demo", "name": "Branch", "objective": "Read an element",
        "parameters": {"target": {"type": "string", "required": True}},
        "outputs": ["button_text"], "risk": "read", "review_required": False,
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "route", "kind": "branch", "condition": {
                "kind": "variable_equals", "variable": "target", "value": "Missing"
            }, "then": "incorrect", "otherwise": "read"},
            {"id": "incorrect", "kind": "assert", "condition": {"kind": "url_equals", "value": "about:blank"}},
            {"id": "read", "kind": "read_text", "selectors": [{"kind": "text", "value": "${target}"}],
             "output": "button_text"},
        ],
    })

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            return await execute(workflow, {"target": "Save"}, page, allowed_origins={base})

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.outputs == {"button_text": "Save"}


def test_action_waits_for_delayed_semantic_target(loopback):
    base, _ = loopback
    workflow = _workflow(base)
    workflow.actions.append(Action.model_validate({
        "id": "observe", "kind": "read_text", "output": "confirmation",
        "timeout_ms": 1000, "selectors": [{"kind": "text", "value": "verified"}],
    }))
    workflow.outputs = ["message", "confirmation"]

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            return await execute(workflow, {"name": "Ada"}, page, allowed_origins={base}, approved=True)

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.outputs["confirmation"] == "verified"


def test_repaired_action_waits_for_postcondition(loopback):
    base, _ = loopback

    class _FakeRecovery:
        async def propose(self, wf, action, error, *, origin=None):
            return (
                RepairProposal(
                    action_id=action.id,
                    selectors=[{"kind": "css", "value": "#save"}],
                    rationale="Use observed save selector.",
                    evidence_refs=["ev:save"],
                ),
                [{"key": "ev:save"}],
            )

    async def run(expected_status: str):
        wf = Workflow.model_validate({
            "version": "1", "id": "repair_post", "name": "repair_post", "objective": "test",
            "risk": "read", "review_required": False, "outputs": ["final_status"],
            "actions": [
                {"id": "go", "kind": "navigate", "url": base},
                {
                    "id": "trigger", "kind": "click", "timeout_ms": 400, "side_effect": False,
                    "selectors": [{"kind": "text", "value": "__missing__"}],
                    "postcondition": {
                        "kind": "text_equals",
                        "selectors": [{"kind": "css", "value": "#status"}],
                        "value": expected_status,
                    },
                },
                {"id": "read", "kind": "read_text", "selectors": [{"kind": "css", "value": "#status"}], "output": "final_status"},
            ],
        })
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf, {}, page, allowed_origins={base}, recovery_runtime=_FakeRecovery())
            finally:
                await browser.close()

    ok_result = asyncio.run(run("verified"))
    assert ok_result.status == "succeeded"
    assert ok_result.outputs == {"final_status": "verified"}

    fail_result = asyncio.run(run("never_appears"))
    assert fail_result.status == "failed"
    assert any(event.get("status") == "repair_failed" for event in fail_result.events)


def test_repaired_action_enforces_page_origin_allowlist():
    base = "http://127.0.0.1:18681"

    class _FakeContext:
        async def route(self, *_args, **_kwargs):
            pass

        async def unroute(self, *_args, **_kwargs):
            pass

    class _FakeLocator:
        def __init__(self, page, selector: str):
            self._page = page
            self._selector = selector

        async def count(self) -> int:
            return 1 if self._selector == "css=#escape" else 0

        async def is_visible(self) -> bool:
            return True

        async def is_enabled(self) -> bool:
            return True

        async def click(self, timeout: int = 0) -> None:
            self._page.url = "https://disallowed.example.test/landing"

    class _FakePage:
        def __init__(self):
            self.url = "about:blank"
            self.context = _FakeContext()

        async def goto(self, url: str, timeout: int = 0) -> None:
            self.url = url

        def get_by_text(self, value: str, exact: bool = True):
            return _FakeLocator(self, f"text={value}")

        def locator(self, value: str):
            return _FakeLocator(self, value)

    class _EscapeRecovery:
        async def propose(self, wf, action, error, *, origin=None):
            return (
                RepairProposal(
                    action_id=action.id,
                    selectors=[{"kind": "css", "value": "#escape"}],
                    rationale="Use escape link.",
                    evidence_refs=["ev:escape"],
                ),
                [{"key": "ev:escape"}],
            )

    wf = Workflow.model_validate({
        "version": "1", "id": "repair_origin", "name": "repair_origin", "objective": "test",
        "risk": "read", "review_required": False,
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "follow", "kind": "click", "timeout_ms": 200, "side_effect": False, "selectors": [{"kind": "text", "value": "__missing__"}]},
        ],
    })

    result = asyncio.run(execute(wf, {}, _FakePage(), allowed_origins={base}, recovery_runtime=_EscapeRecovery()))
    assert result.status == "failed"
    assert any(
        event.get("status") == "repair_failed" and "origin" in event.get("error", "")
        for event in result.events
    )


def test_replay_blocked_unresolved_write_returns_uncertain(loopback):
    base, _ = loopback
    wf = Workflow.model_validate({
        "version": "1", "id": "replay_uncertain", "name": "replay_uncertain", "objective": "test",
        "risk": "write", "review_required": True, "outputs": ["status"],
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
            {"id": "after", "kind": "read_text", "selectors": [{"kind": "css", "value": "#status"}], "output": "status"},
        ],
    })
    ledger = ReplayLedger()
    ledger.record(wf.actions[1], succeeded=False, uncertain=True)

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf, {}, page, allowed_origins={base}, approved=True, replay_ledger=ledger)
            finally:
                await browser.close()

    result = asyncio.run(run())
    assert result.status == "uncertain"
    assert result.outputs == {}
    assert not any(event.get("action_id") == "after" for event in result.events)


def test_replay_completed_write_skipped_and_satisfies_depends_on(loopback):
    base, _ = loopback
    wf = Workflow.model_validate({
        "version": "1", "id": "replay_completed", "name": "replay_completed", "objective": "test",
        "risk": "write", "review_required": True, "outputs": ["status"],
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
            {"id": "after", "kind": "read_text", "selectors": [{"kind": "css", "value": "#status"}], "output": "status", "depends_on": ["save"]},
        ],
    })
    ledger = ReplayLedger()
    ledger.record(wf.actions[1], succeeded=True)

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf, {}, page, allowed_origins={base}, approved=True, replay_ledger=ledger)
            finally:
                await browser.close()

    result = asyncio.run(run())
    assert result.status == "succeeded"
    assert result.outputs == {"status": "ready"}
    assert any(event.get("action_id") == "save" and event.get("status") == "replay_blocked" and event.get("satisfied") is True for event in result.events)


def test_workflow_postconditions_wait_up_to_bounded_timeout(loopback, monkeypatch):
    import workflowcapture.executor as executor_mod

    base, _ = loopback
    wf = _workflow(base)
    wf.postconditions = [
        {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "verified"}
    ]

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf, {"name": "Ada"}, page, allowed_origins={base}, approved=True)
            finally:
                await browser.close()

    # #status transitions from 'saved' to 'verified' after 120ms; postcondition must wait and succeed.
    ok_res = asyncio.run(run())
    assert ok_res.status == "succeeded"

    # When postcondition never holds, it must fail after the bounded timeout.
    monkeypatch.setattr(executor_mod, "_DEFAULT_TIMEOUT_MS", 250)
    wf_fail = _workflow(base)
    wf_fail.postconditions = [
        {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "never_arrives"}
    ]

    async def run_fail():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf_fail, {"name": "Ada"}, page, allowed_origins={base}, approved=True)
            finally:
                await browser.close()

    fail_res = asyncio.run(run_fail())
    assert fail_res.status == "failed"
    assert "timed out" in (fail_res.error or "")
