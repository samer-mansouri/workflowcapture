from __future__ import annotations

import asyncio
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright
import pytest

from workflowcapture.api.jobs import JobWorker, StoreJobRepository
from workflowcapture.api.postgres import PostgresStore
from workflowcapture.api.store import Store


class _Handler(BaseHTTPRequestHandler):
    hits = 0
    save_calls = 0

    def do_GET(self):  # noqa: N802
        type(self).hits += 1
        body = (
            b'<div id="status">ready</div>'
            b'<button id="save" onclick="fetch(\'/saved\', {method:\'POST\'}).then(() => { document.getElementById(\'status\').textContent = \'saved\'; })">Save</button>'
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        type(self).save_calls += 1
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_args):
        pass


def _server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


def _workflow(base: str) -> dict:
    return {
        "version": "1", "id": "job", "name": "job", "objective": "click",
        "risk": "write", "review_required": True,
        "postconditions": [
            {"kind": "text_equals", "selectors": [{"kind": "css", "value": "#status"}], "value": "saved"},
        ],
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
        ],
    }


@pytest.mark.skipif(
    not os.getenv("WORKFLOWCAPTURE_TEST_POSTGRES_URL"),
    reason="WORKFLOWCAPTURE_TEST_POSTGRES_URL is required",
)
def test_postgres_worker_claim_recovery_finish_and_browser_effect():
    url = os.environ["WORKFLOWCAPTURE_TEST_POSTGRES_URL"]
    project_id = f"project-{uuid.uuid4()}"
    store = PostgresStore(url)
    base_server, base_thread, base = _server()
    store.add_project(project_id, "project", f"key-{uuid.uuid4()}", allowed_origins=[base], allow_private_origins=True)
    store._execute(
        "UPDATE executions SET status='uncertain', error='isolated integration cleanup' WHERE project_id=? AND status='queued'",
        (project_id,),
    )
    store._conn.commit()
    initial_hits = _Handler.hits
    initial_save_calls = _Handler.save_calls
    try:
        store.create_workflow(project_id, "job", _workflow(base))
        failed_job = store.execution(project_id, "job", 1, {}, 30, approved=True)
        repository = StoreJobRepository(store)

        failed = repository.claim_next("finish-worker")
        while failed is not None and str(failed["id"]) != failed_job["id"]:
            repository.finish(failed["id"], "failed", {}, "isolated test cleanup")
            failed = repository.claim_next("finish-worker")
        assert failed is not None and str(failed["id"]) == failed_job["id"]
        repository.finish(failed["id"], "failed", {"partial": True}, "persisted failure")

        stale_job = store.execution(project_id, "job", 1, {}, 30, approved=True)
        stale = repository.claim_next("old-worker")
        while stale is not None and str(stale["id"]) != stale_job["id"]:
            repository.finish(stale["id"], "failed", {}, "isolated test cleanup")
            stale = repository.claim_next("old-worker")
        assert stale is not None and str(stale["id"]) == stale_job["id"]
        store._execute(
            "UPDATE executions SET claimed_at=NOW() - INTERVAL '311 seconds' WHERE id=?",
            (stale_job["id"],),
        )
        store._conn.commit()
        assert repository.recover_running("new-worker") == 1
        assert repository.claim_next("new-worker") is None
        assert store._conn.info.transaction_status.name == "IDLE"

        browser_job = store.execution(project_id, "job", 1, {}, 30, approved=True)

        async def run_browser_job():
            async with async_playwright() as playwright:
                async def browser():
                    return await playwright.chromium.launch()
                worker = JobWorker(repository, browser, allowed_origins={base}, allow_private_origins=True)
                return await worker.run_once()

        result = asyncio.run(run_browser_job())
        assert result is not None and result.status == "succeeded", result.error
        assert _Handler.hits == initial_hits + 1
        assert _Handler.save_calls == initial_save_calls + 1

        store.close()
        store = PostgresStore(url)
        assert store.get_execution(project_id, failed_job["id"])["outputs"] == {"partial": True}
        persisted_failure = store.get_execution(project_id, failed_job["id"])
        assert persisted_failure["status"] == "failed"
        assert persisted_failure["error"] == "persisted failure"
        assert store.get_execution(project_id, stale_job["id"])["status"] == "uncertain"
        assert store.get_execution(project_id, browser_job["id"])["status"] == "succeeded"
    finally:
        store.close()
        base_server.shutdown()
        base_thread.join()


def test_worker_consumes_queued_job_with_real_browser_effect(tmp_path):
    server, thread, base = _server()
    initial_hits = _Handler.hits
    initial_save_calls = _Handler.save_calls
    store = Store(f"sqlite:///{tmp_path / 'jobs.db'}")
    store.add_project("p", "project", "test-api-key-jobs-1", allowed_origins=[base], allow_private_origins=True)
    store.create_workflow("p", "job", _workflow(base))
    job = store.execution("p", "job", 1, {}, 30, approved=True)
    repository = StoreJobRepository(store)

    async def run():
        async with async_playwright() as playwright:
            async def browser():
                return await playwright.chromium.launch()
            worker = JobWorker(repository, browser)
            return await worker.run_once()

    try:
        result = asyncio.run(run())
        assert result is not None and result.status == "succeeded"
        persisted = store.get_execution("p", job["id"])
        assert persisted["status"] == "succeeded"
        assert [ev["event_type"] for ev in persisted["events"]] == ["execution", "execution", "action", "action", "execution"]
        assert [ev["status"] for ev in persisted["events"]] == ["queued", "running", "succeeded", "succeeded", "succeeded"]
        assert _Handler.hits == initial_hits + 1
        assert _Handler.save_calls == initial_save_calls + 1
    finally:
        server.shutdown()
        thread.join()
        store._conn.close()


def test_restart_recovery_marks_running_uncertain_without_requeue(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'jobs.db'}")
    store.add_project("p", "project", "test-api-key-jobs-2")
    store.create_workflow("p", "job", {"version": "1", "id": "job", "name": "job", "objective": "x", "risk": "read", "review_required": False, "actions": []})
    job = store.execution("p", "job", 1, {})
    repository = StoreJobRepository(store)
    claimed = repository.claim_next("old-worker")
    assert claimed["id"] == job["id"]
    store._execute("UPDATE executions SET claimed_at=datetime('now', '-311 seconds') WHERE id=?", (job["id"],))
    store._conn.commit()
    assert repository.recover_running("new-worker") == 1
    recovered = store.get_execution("p", job["id"])
    assert recovered["status"] == "uncertain"
    assert any(ev["event_type"] == "recovery" and ev["status"] == "uncertain" for ev in recovered["events"])
    assert repository.claim_next("new-worker") is None
    store._conn.close()


def test_worker_invokes_injectable_recovery_hook_on_failure(tmp_path):
    server, thread, base = _server()
    store = Store(f"sqlite:///{tmp_path / 'jobs.db'}")
    store.add_project("p", "project", "test-api-key-jobs-3", allowed_origins=[base], allow_private_origins=True)
    broken_workflow = {
        "version": "1",
        "id": "broken",
        "name": "broken",
        "objective": "fail on missing selector",
        "risk": "read",
        "review_required": False,
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {
                "id": "click_missing",
                "kind": "click",
                "selectors": [{"kind": "css", "value": "#does-not-exist"}],
                "side_effect": False,
                "timeout_ms": 200,
            },
        ],
    }
    store.create_workflow("p", "broken", broken_workflow)
    job = store.execution("p", "broken", 1, {}, 30)
    repository = StoreJobRepository(store)

    class RuntimeHook:
        async def propose(self, workflow, action, error, *, origin=None):
            assert workflow.id == "broken"
            assert action.id == "click_missing"
            assert origin == base
            return (
                {
                    "action_id": action.id,
                    "selectors": [{"kind": "css", "value": "#save"}],
                    "rationale": "Found #save button in graph evidence.",
                    "evidence_refs": ["rev:click_missing"],
                },
                [{"key": "rev:click_missing"}],
            )

    async def run():
        async with async_playwright() as playwright:
            async def browser():
                return await playwright.chromium.launch()

            worker = JobWorker(
                repository,
                browser,
                allowed_origins={base},
                allow_private_origins=True,
                recovery_hook=RuntimeHook(),
            )
            return await worker.run_once()

    try:
        result = asyncio.run(run())
        assert result is not None and result.status == "failed"
        persisted = store.get_execution("p", job["id"])
        assert persisted["status"] == "failed"
        recovery_events = [ev for ev in persisted["events"] if ev["event_type"] == "recovery"]
        assert len(recovery_events) == 1
        assert recovery_events[0]["status"] == "proposed"
        assert recovery_events[0]["action_id"] == "click_missing"
        assert recovery_events[0]["detail"]["evidence_count"] == 1
    finally:
        server.shutdown()
        thread.join()
        store._conn.close()


def test_worker_persists_uncertain_when_write_has_no_postcondition(tmp_path):
    server, thread, base = _server()
    store = Store(f"sqlite:///{tmp_path / 'jobs.db'}")
    store.add_project("p", "project", "test-api-key-jobs-4", allowed_origins=[base], allow_private_origins=True)
    unconfirmed_wf = {
        "version": "1", "id": "unconfirmed", "name": "unconfirmed", "objective": "click without postcondition",
        "risk": "write", "review_required": True,
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
        ],
    }
    store.create_workflow("p", "unconfirmed", unconfirmed_wf)
    job = store.execution("p", "unconfirmed", 1, {}, 30, approved=True)
    repository = StoreJobRepository(store)

    async def run():
        async with async_playwright() as playwright:
            async def browser():
                return await playwright.chromium.launch()
            worker = JobWorker(repository, browser)
            return await worker.run_once()

    try:
        result = asyncio.run(run())
        assert result is not None and result.status == "uncertain"
        assert "write dispatched but not confirmed" in (result.error or "")
        persisted = store.get_execution("p", job["id"])
        assert persisted["status"] == "uncertain"
        assert "write dispatched but not confirmed" in (persisted["error"] or "")
    finally:
        server.shutdown()
        thread.join()
        store._conn.close()
