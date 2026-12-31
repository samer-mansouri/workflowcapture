from __future__ import annotations

import asyncio
import json
import threading
import time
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
        "postconditions": [
            {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "verified"},
        ],
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "fill", "kind": "fill", "selectors": [{"kind": "label", "value": "Name"}], "value": "${name}"},
            {"id": "click", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True, "evidence": ["screenshot"]},
            {"id": "read", "kind": "read_text", "selectors": [{"kind": "css", "value": "#output"}], "output": "message"},
        ],
    })


def _allow_slow_pages(workflow: Workflow) -> Workflow:
    """Give page steps a normal limit, so that only the tested condition uses the short default."""
    for action in workflow.actions:
        if action.kind in {"navigate", "fill", "click"}:
            action.timeout_ms = 10_000
    return workflow


def test_real_browser_order_outputs_side_effects_and_evidence(loopback, tmp_path: Path):
    base, _server_obj = loopback

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            result = await execute(_workflow(base), {"name": "Ada"}, page,
                                   allowed_origins={base}, approved=True, allow_private_origins=True, evidence_dir=tmp_path)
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
            result = await execute(workflow, {}, page, allowed_origins={base}, approved=True, allow_private_origins=True)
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
            result = await execute(workflow, {}, page, allowed_origins={base + "/not-an-origin"}, allow_private_origins=True)
            await browser.close()
            return result

    result = asyncio.run(run())
    assert result.status == "failed"
    assert "origin" in result.error or "navigation" in result.error


def test_side_effect_is_not_retried(loopback):
    base, _server_obj = loopback
    workflow = Workflow.model_validate({
        "version": "1", "id": "once", "name": "once", "objective": "test", "risk": "write", "review_required": True,
        "postconditions": [
            {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "verified"},
        ],
        "actions": [{"id": "go", "kind": "navigate", "url": base},
                    {"id": "click", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True, "retries": 0}],
    })

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            result = await execute(workflow, {}, page, allowed_origins={base}, approved=True, allow_private_origins=True)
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
            return await execute(workflow, {"target": "Save"}, page, allowed_origins={base}, allow_private_origins=True)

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
            return await execute(workflow, {"name": "Ada"}, page, allowed_origins={base}, approved=True, allow_private_origins=True)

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
                return await execute(wf, {}, page, allowed_origins={base}, allow_private_origins=True, recovery_runtime=_FakeRecovery())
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

    result = asyncio.run(execute(wf, {}, _FakePage(), allowed_origins={base}, allow_private_origins=True, recovery_runtime=_EscapeRecovery()))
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
                return await execute(wf, {}, page, allowed_origins={base}, approved=True, allow_private_origins=True, replay_ledger=ledger)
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
        "postconditions": [
            {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "ready"},
        ],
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
                return await execute(wf, {}, page, allowed_origins={base}, approved=True, allow_private_origins=True, replay_ledger=ledger)
            finally:
                await browser.close()

    result = asyncio.run(run())
    # "ready" is also the text before saving, so a resumed run cannot treat it as confirmation.
    assert result.status == "uncertain"
    assert result.outputs == {"status": "ready"}
    assert not any(event.get("action_id") == "save" and event.get("status") == "started" for event in result.events)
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
                return await execute(wf, {"name": "Ada"}, page, allowed_origins={base}, approved=True, allow_private_origins=True)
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
    _allow_slow_pages(wf_fail)

    async def run_fail():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf_fail, {"name": "Ada"}, page, allowed_origins={base}, approved=True, allow_private_origins=True)
            finally:
                await browser.close()

    fail_res = asyncio.run(run_fail())
    assert fail_res.status == "uncertain"
    assert "write dispatched but not confirmed" in (fail_res.error or "")
    assert "timed out" in (fail_res.error or "")

    # Read workflow postcondition timeout still returns 'failed'.
    wf_read_fail = Workflow.model_validate({
        "version": "1", "id": "read_fail", "name": "read_fail", "objective": "test",
        "risk": "read", "review_required": False,
        "postconditions": [{"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "never_arrives"}],
        "actions": [{"id": "go", "kind": "navigate", "url": base}],
    })
    _allow_slow_pages(wf_read_fail)

    async def run_read_fail():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                return await execute(wf_read_fail, {}, page, allowed_origins={base}, allow_private_origins=True)
            finally:
                await browser.close()

    read_fail_res = asyncio.run(run_read_fail())
    assert read_fail_res.status == "failed"
    assert "timed out" in (read_fail_res.error or "")


def test_write_without_postcondition_or_rejected_by_page_returns_uncertain_with_scrubbed_alert(monkeypatch):
    import workflowcapture.executor as executor_mod

    class _AlertHandler(BaseHTTPRequestHandler):
        save_calls = 0

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/created/"):
                body = b"<!doctype html><html><body><div>Created</div></body></html>"
            else:
                body = b"""<!doctype html><html><body>
                <label for="email">Email</label><input id="email">
                <label for="pwd">Password</label><input id="pwd">
                <button id="save" type="button">Save</button>
                <div id="alert-box" role="alert" style="display:none"></div>
                <script>
                save.onclick = () => {
                  const v = document.getElementById('email').value;
                  const p = document.getElementById('pwd').value;
                  if (v === 'reject') {
                    const box = document.getElementById('alert-box');
                    box.style.display = 'block';
                    box.textContent = 'Email rejected; token=secret123 Bearer tok_abc ' + p + ' ' + 'x'.repeat(300);
                  } else if (v === 'ok') {
                    setTimeout(() => { history.pushState({}, '', '/created/99?mode=view'); }, 80);
                  }
                };
                </script></body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _AlertHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(executor_mod, "_DEFAULT_TIMEOUT_MS", 1_000)

    try:
        # 1. Write workflow with NO postcondition must return 'uncertain' with 'write dispatched but not confirmed'.
        wf_no_post = Workflow.model_validate({
            "version": "1", "id": "no_post", "name": "no_post", "objective": "write",
            "risk": "write", "review_required": True,
            "actions": [
                {"id": "go", "kind": "navigate", "url": base + "/form"},
                {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
            ],
        })

        # 2. Write workflow with url_template succeeds when redirected, and returns 'uncertain' + scrubbed alert when staying on form.
        wf_tpl = Workflow.model_validate({
            "version": "1", "id": "with_tpl", "name": "with_tpl", "objective": "write",
            "parameters": {
                "email": {"type": "string", "required": True},
                "password": {"type": "string", "required": True},
            },
            "risk": "write", "review_required": True,
            "postconditions": [{"kind": "url_template", "value": f"{base}/created/{{int}}?mode=view"}],
            "actions": [
                {"id": "go", "kind": "navigate", "url": base + "/form"},
                {"id": "fill_email", "kind": "fill", "selectors": [{"kind": "label", "value": "Email"}], "value": "${email}", "side_effect": False},
                {"id": "fill_pwd", "kind": "fill", "selectors": [{"kind": "label", "value": "Password"}], "value": "${password}", "side_effect": False},
                {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
            ],
        })

        _allow_slow_pages(wf_no_post)
        _allow_slow_pages(wf_tpl)

        async def run_all():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                try:
                    p1 = await browser.new_page()
                    no_post_res = await execute(wf_no_post, {}, p1, allowed_origins={base}, approved=True, allow_private_origins=True)

                    # A check that already held on the form proves nothing about the write.
                    for already_true in (
                        {"postconditions": [{"kind": "visible", "selectors": [{"kind": "css", "value": "#save"}]}]},
                        {"actions": [
                            *wf_no_post.model_dump(exclude_none=True)["actions"],
                            {"id": "check", "kind": "assert",
                             "condition": {"kind": "visible", "selectors": [{"kind": "css", "value": "#save"}]}},
                        ]},
                    ):
                        weak = Workflow.model_validate({**wf_no_post.model_dump(exclude_none=True), **already_true})
                        weak_page = await browser.new_page()
                        weak_res = await execute(weak, {}, weak_page, allowed_origins={base}, approved=True, allow_private_origins=True)
                        assert weak_res.status == "uncertain", already_true
                        assert "write dispatched but not confirmed" in (weak_res.error or "")

                    p2 = await browser.new_page()
                    ok_res = await execute(wf_tpl, {"email": "ok", "password": "MySecretPassword99"}, p2, allowed_origins={base}, approved=True, allow_private_origins=True)

                    p3 = await browser.new_page()
                    ledger = ReplayLedger()
                    rej_res = await execute(
                        wf_tpl,
                        {"email": "reject", "password": "MySecretPassword99"},
                        p3,
                        allowed_origins={base},
                        approved=True,
                        allow_private_origins=True,
                        replay_ledger=ledger,
                    )
                    # Attempting replay must not repeat the write.
                    p4 = await browser.new_page()
                    replay_res = await execute(
                        wf_tpl,
                        {"email": "reject", "password": "MySecretPassword99"},
                        p4,
                        allowed_origins={base},
                        approved=True,
                        allow_private_origins=True,
                        replay_ledger=ledger,
                    )
                    return no_post_res, ok_res, rej_res, replay_res
                finally:
                    await browser.close()

        no_post_res, ok_res, rej_res, replay_res = asyncio.run(run_all())
        assert no_post_res.status == "uncertain"
        assert "write dispatched but not confirmed" in (no_post_res.error or "")

        assert ok_res.status == "succeeded", ok_res.error

        assert rej_res.status == "uncertain"
        assert "write dispatched but not confirmed" in (rej_res.error or "")
        assert "Email rejected" in (rej_res.error or "")
        assert "secret123" not in (rej_res.error or "")
        assert "tok_abc" not in (rej_res.error or "")
        assert "MySecretPassword99" not in (rej_res.error or "")
        alert_part = (rej_res.error or "").split("page alert: ", 1)[1]
        assert len(alert_part) <= 200
        assert len([e for e in rej_res.events if e.get("action_id") == "save" and e.get("status") == "started"]) == 1

        assert replay_res.status == "uncertain"
        assert not any(e.get("action_id") == "save" and e.get("status") == "started" for e in replay_res.events)
    finally:
        server.shutdown()
        thread.join()


def test_inline_save_end_to_end_observe_compile_and_execute(monkeypatch):
    import workflowcapture.executor as executor_mod
    from workflowcapture.compiler import compile_recording
    from workflowcapture.recorder import Recorder

    class _InlineEditorHandler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/already-shown":
                body = b"""<!doctype html><html><body>
                    <span id="view-name">Bob</span>
                    <div id="form-box">
                      <label for="name">Name</label><input id="name">
                      <button id="save" type="button">Save</button>
                    </div>
                    <script>
                      document.getElementById('save').onclick = () => {};
                    </script>
                </body></html>"""
            else:
                body = b"""<!doctype html><html><body>
                    <div id="form-box">
                      <label for="name">Name</label><input id="name">
                      <button id="save" type="button">Save</button>
                      <div id="err" role="alert" style="display:none"></div>
                    </div>
                    <div id="view-box" style="display:none">
                      <span id="view-name"></span>
                    </div>
                    <script>
                      document.getElementById('save').onclick = () => {
                        const val = document.getElementById('name').value.trim();
                        if (val === 'REJECT') {
                          const err = document.getElementById('err');
                          err.textContent = 'Save rejected by validation';
                          err.style.display = 'block';
                          return;
                        }
                        setTimeout(() => {
                          document.getElementById('form-box').style.display = 'none';
                          document.getElementById('view-name').textContent = val;
                          document.getElementById('view-box').style.display = 'block';
                        }, 40);
                      };
                    </script>
                </body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    class _CompileProvider:
        def __init__(self, base: str):
            self.base = base

        async def complete(self, prompt: str):
            return {
                "workflow": {
                    "version": "1", "id": "inline_edit", "name": "Inline Edit", "objective": "Save name inline",
                    "parameters": {"name": {"type": "string", "required": True, "min_length": 1}},
                    "outputs": [], "preconditions": [], "postconditions": [],
                    "evidence": ["event 1", "event 2", "event 3", "event 4"],
                    "risk": "write", "review_required": True,
                    "actions": [
                        {"id": "go", "kind": "navigate", "url": self.base + "/", "evidence": ["event 1"]},
                        {"id": "fill_name", "kind": "fill", "selectors": [{"kind": "label", "value": "Name"}],
                         "value": "${name}", "side_effect": False, "evidence": ["event 2"]},
                        {"id": "save", "kind": "click", "selectors": [{"kind": "role", "role": "button", "value": "Save"}],
                         "side_effect": True, "evidence": ["event 3"]},
                    ],
                },
                "decisions": [{"action_id": "save", "explanation": "Submit inline edit.", "evidence": ["event 3", "event 4"]}],
                "warnings": [],
            }

    server = ThreadingHTTPServer(("127.0.0.1", 0), _InlineEditorHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(executor_mod, "_DEFAULT_TIMEOUT_MS", 1_000)

    try:
        async def run():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                try:
                    # 1. Record valid inline save with "Alice".
                    rec_ctx = await browser.new_context()
                    recorder = Recorder({base}, allow_private_origins=True)
                    await recorder.start(rec_ctx)
                    rec_page = await rec_ctx.new_page()
                    await rec_page.goto(base + "/")
                    await rec_page.locator("#name").fill("Alice")
                    await rec_page.locator("#save").click()
                    await rec_page.wait_for_timeout(100)
                    recording = await recorder.stop()

                    # 2. Compile recording -> derives text_equals postcondition from observe event.
                    compilation = await compile_recording(recording, _CompileProvider(base))
                    _allow_slow_pages(compilation.workflow)

                    # 3. Execute with different valid input -> succeeded.
                    ok_page = await browser.new_page()
                    ok_res = await execute(
                        compilation.workflow,
                        {"name": "Bob"},
                        ok_page,
                        allowed_origins={base},
                        approved=True,
                        allow_private_origins=True,
                    )

                    # 4. Execute with rejected input (element stays missing) -> uncertain.
                    rej_page = await browser.new_page()
                    rej_res = await execute(
                        compilation.workflow,
                        {"name": "REJECT"},
                        rej_page,
                        allowed_origins={base},
                        approved=True,
                        allow_private_origins=True,
                    )

                    # 5. Execute when text_equals is already true before the write -> uncertain.
                    already_wf = compilation.workflow.model_copy(
                        update={
                            "actions": [
                                Action.model_validate(
                                    {"id": "go", "kind": "navigate", "url": base + "/already-shown", "timeout_ms": 10_000}
                                ),
                                *compilation.workflow.actions[1:],
                            ]
                        }
                    )
                    already_page = await browser.new_page()
                    already_res = await execute(
                        already_wf,
                        {"name": "Bob"},
                        already_page,
                        allowed_origins={base},
                        approved=True,
                        allow_private_origins=True,
                    )
                    return recording, compilation, ok_res, rej_res, already_res
                finally:
                    await browser.close()

        recording, compilation, ok_res, rej_res, already_res = asyncio.run(run())
        assert [e["kind"] for e in recording["events"]] == ["navigate", "fill", "click", "observe"]
        assert [c.model_dump(exclude_none=True) for c in compilation.workflow.postconditions] == [
            {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#view-name"}], "value": "${name}"}
        ]
        assert compilation.warnings == []

        assert ok_res.status == "succeeded", ok_res.error

        assert rej_res.status == "uncertain"
        assert "write dispatched but not confirmed" in (rej_res.error or "")
        assert "Save rejected by validation" in (rej_res.error or "")

        assert already_res.status == "uncertain"
        assert "write dispatched but not confirmed" in (already_res.error or "")
    finally:
        server.shutdown()
        thread.join()


@pytest.mark.parametrize("proof", ["skipped_final_write", "variable", "hidden_text"])
def test_weak_evidence_does_not_confirm_a_write(monkeypatch, proof):
    import workflowcapture.executor as executor_mod

    monkeypatch.setattr(executor_mod, "_DEFAULT_TIMEOUT_MS", 300)
    save = {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True}
    extra: list[dict] = []
    postconditions: list[dict] = []
    if proof == "skipped_final_write":
        extra = [{**save, "id": "finish", "condition": {
            "kind": "visible", "selectors": [{"kind": "css", "value": "#never"}],
        }}]
    elif proof == "variable":
        extra = [
            {"id": "note", "kind": "assign", "output": "done", "value": "yes"},
            {"id": "check", "kind": "assert", "condition": {"kind": "variable_equals", "variable": "done", "value": "yes"}},
        ]
    else:
        postconditions = [{"kind": "text_equals", "selectors": [{"kind": "css", "value": "#hidden"}], "value": "Saved"}]
    workflow = Workflow.model_validate({
        "version": "1", "id": "w", "name": "w", "objective": "w", "risk": "write", "review_required": True,
        "postconditions": postconditions,
        "actions": [{"id": "open", "kind": "navigate", "url": "http://app.example.test/"}, save, *extra],
    })
    page_html = (
        "<button id=save onclick=\"document.querySelector('#hidden').textContent='Saved'\">Save</button>"
        "<p id=never style='display:none'>x</p><p id=hidden style='display:none'></p>"
    )

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            with ThreadingHTTPServer(("127.0.0.1", 0), _static_page(page_html)) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                base = f"http://127.0.0.1:{server.server_port}"
                workflow.actions[0].url = f"{base}/"
                _allow_slow_pages(workflow)
                result = await execute(
                    workflow, {}, page, allowed_origins={base}, approved=True, allow_private_origins=True
                )
                server.shutdown()
            await browser.close()
            return result

    result = asyncio.run(run())
    assert {"action_id": "save", "kind": "click", "status": "succeeded"} in result.events
    assert result.status == "uncertain", result


def _static_page(html: str) -> type[BaseHTTPRequestHandler]:
    class _Page(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *_args):
            pass

    return _Page


def test_step_timeout_is_named_in_the_error():
    class _SlowPage(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            time.sleep(1)

        def log_message(self, *_args):
            pass

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            with ThreadingHTTPServer(("127.0.0.1", 0), _SlowPage) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                base = f"http://127.0.0.1:{server.server_port}"
                workflow = Workflow.model_validate({
                    "version": "1", "id": "w", "name": "w", "objective": "w", "risk": "read", "review_required": False,
                    "actions": [{"id": "open", "kind": "navigate", "url": f"{base}/", "timeout_ms": 200}],
                })
                result = await execute(workflow, {}, page, allowed_origins={base}, allow_private_origins=True)
                await browser.close()
                server.shutdown()
            return result

    result = asyncio.run(run())
    assert result.status == "failed"
    assert "action open failed: " in (result.error or "")
    assert "timed out" in (result.error or "").lower() or "timeout" in (result.error or "").lower()
