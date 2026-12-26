from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright

from workflowcapture.api.jobs import JobWorker, StoreJobRepository
from workflowcapture.api.store import Store


class _Handler(BaseHTTPRequestHandler):
    hits = 0
    save_calls = 0

    def do_GET(self):  # noqa: N802
        type(self).hits += 1
        body = b'<button id="save" onclick="fetch(\'/saved\', {method:\'POST\'})">Save</button>'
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
        "actions": [
            {"id": "go", "kind": "navigate", "url": base},
            {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
        ],
    }


def test_worker_consumes_queued_job_with_real_browser_effect(tmp_path):
    server, thread, base = _server()
    store = Store(f"sqlite:///{tmp_path / 'jobs.db'}")
    store.add_project("p", "project", "key")
    store.create_workflow("p", "job", _workflow(base))
    job = store.execution("p", "job", 1, {}, 30)
    repository = StoreJobRepository(store)

    async def run():
        async with async_playwright() as playwright:
            async def browser():
                return await playwright.chromium.launch()
            worker = JobWorker(repository, browser, approved=True, allowed_origins={base})
            return await worker.run_once()

    try:
        result = asyncio.run(run())
        assert result is not None and result.status == "succeeded"
        assert store.get_execution("p", job["id"])["status"] == "succeeded"
        assert _Handler.hits == 1
        assert _Handler.save_calls == 1
    finally:
        server.shutdown()
        thread.join()
        store._conn.close()


def test_restart_recovery_marks_running_uncertain_without_requeue(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'jobs.db'}")
    store.add_project("p", "project", "key")
    store.create_workflow("p", "job", {"version": "1", "id": "job", "name": "job", "objective": "x", "risk": "read", "review_required": False, "actions": []})
    job = store.execution("p", "job", 1, {})
    repository = StoreJobRepository(store)
    claimed = repository.claim_next("old-worker")
    assert claimed["id"] == job["id"]
    store._execute("UPDATE executions SET claimed_at=datetime('now', '-311 seconds') WHERE id=?", (job["id"],))
    store._conn.commit()
    assert repository.recover_running("new-worker") == 1
    assert store.get_execution("p", job["id"])["status"] == "uncertain"
    assert repository.claim_next("new-worker") is None
    store._conn.close()
