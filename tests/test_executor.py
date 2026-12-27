from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from workflowcapture.executor import execute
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
