"""Regression tests reproducing SEC-001, SEC-003, SEC-006, SEC-007, SEC-010, SEC-011, SEC-016, SEC-018, SEC-019."""
from __future__ import annotations

import asyncio
import importlib.metadata
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient
from packaging.version import Version
from playwright.async_api import async_playwright

from workflowcapture.api.app import create_app
from workflowcapture.api.jobs import JobWorker, StoreJobRepository
from workflowcapture.api.store import Store


class _SecretTargetHandler(BaseHTTPRequestHandler):
    hits = 0
    side_effect_hits = 0

    def do_GET(self):  # noqa: N802
        type(self).hits += 1
        if self.path == "/secret":
            body = b'<div id="out">INTERNAL_METADATA_SECRET</div>'
        elif self.path == "/postcondition_fail":
            body = b'<button id="save" onclick="fetch(\'/mutate\', {method:\'POST\'})">Save</button>'
        else:
            body = b'<div id="ok">OK</div>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        type(self).side_effect_hits += 1
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_args):
        pass


def _local_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SecretTargetHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


def _valid_key(suffix: str = "1") -> str:
    return f"valid-api-key-token-{suffix}-123456"


def _headers(project_id: str, key: str) -> dict[str, str]:
    return {"X-Project-ID": project_id, "Authorization": f"Bearer {key}"}


def test_sec001_worker_fails_closed_without_project_origins_and_blocks_private_without_opt_in(tmp_path):
    server, thread, base = _local_server()
    initial_hits = _SecretTargetHandler.hits
    store = Store(f"sqlite:///{tmp_path / 'sec001.db'}")
    store.add_project("p1", "Project One", _valid_key("sec001"))
    wf = {
        "version": "1",
        "id": "ssrf",
        "name": "ssrf",
        "objective": "read local secret",
        "outputs": ["secret"],
        "risk": "read",
        "review_required": False,
        "actions": [
            {"id": "go", "kind": "navigate", "url": f"{base}/secret"},
            {"id": "read", "kind": "read_text", "selectors": [{"kind": "css", "value": "#out"}], "output": "secret"},
        ],
    }
    store.create_workflow("p1", "ssrf", wf)
    job = store.execution("p1", "ssrf", 1, {})
    repo = StoreJobRepository(store)

    async def run():
        async with async_playwright() as pw:
            async def browser():
                return await pw.chromium.launch()

            # 1. Default JobWorker (no allowed_origins, no project origins configured) MUST fail closed.
            worker = JobWorker(repo, browser)
            return await worker.run_once()

    try:
        result = asyncio.run(run())
        assert result is not None and result.status == "failed"
        persisted = store.get_execution("p1", job["id"])
        assert persisted["status"] == "failed"
        assert "INTERNAL_METADATA_SECRET" not in str(persisted["outputs"])
        assert _SecretTargetHandler.hits == initial_hits

        # 2. Configuring loopback origin WITHOUT allow_private_origins=True must be rejected.
        try:
            store.set_project_origins("p1", [base], allow_private_origins=False)
            rejected = False
        except ValueError:
            rejected = True
        assert rejected, "loopback origin must require explicit allow_private_origins opt-in"
    finally:
        server.shutdown()
        thread.join()
        store._conn.close()


def test_sec003_sqlite_recover_running_handles_iso8601_t_timestamps(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'sec003.db'}")
    store.add_project("p1", "Project One", _valid_key("sec003"))
    store.create_workflow(
        "p1",
        "wf",
        {"version": "1", "id": "wf", "name": "wf", "objective": "x", "risk": "read", "review_required": False, "actions": []},
    )
    job = store.execution("p1", "wf", 1, {})
    repo = StoreJobRepository(store)
    claimed = repo.claim_next("worker-1")
    assert claimed is not None

    stale_iso = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
    store._execute("UPDATE executions SET claimed_at=? WHERE id=?", (stale_iso, job["id"]))
    store._conn.commit()

    recovered = repo.recover_running("worker-2")
    assert recovered == 1
    assert store.get_execution("p1", job["id"])["status"] == "uncertain"
    store._conn.close()


def test_sec006_api_rejects_oversized_body_on_all_post_endpoints(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'sec006.db'}")
    key = _valid_key("sec006")
    store.add_project("p1", "Project One", key)
    client = TestClient(create_app(store))

    oversized_workflow = {
        "workflow": {
            "version": "1",
            "id": "huge",
            "name": "huge",
            "objective": "test",
            "actions": [{"id": "go", "kind": "navigate", "url": "https://example.test"}],
            "evidence": ["x" * 2_000_000],
            "risk": "read",
            "review_required": False,
        }
    }
    resp = client.post("/v1/recordings", headers=_headers("p1", key), json=oversized_workflow)
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "payload_too_large"

    # Also enforce limit when Content-Length header is omitted (streaming/chunked).
    import json as _json

    raw_bytes = _json.dumps(oversized_workflow).encode("utf-8")

    def _chunk_gen():
        for i in range(0, len(raw_bytes), 65536):
            yield raw_bytes[i : i + 65536]

    chunked_resp = client.post(
        "/v1/recordings",
        headers={**_headers("p1", key), "Content-Type": "application/json"},
        content=_chunk_gen(),
    )
    assert chunked_resp.status_code == 413
    store._conn.close()


def test_sec007_no_global_approval_override_and_records_who_and_when(tmp_path, monkeypatch):
    server, thread, base = _local_server()
    initial_side_effects = _SecretTargetHandler.side_effect_hits
    monkeypatch.setenv("WORKFLOWCAPTURE_EXECUTION_APPROVED", "true")
    store = Store(f"sqlite:///{tmp_path / 'sec007.db'}")
    key = _valid_key("sec007")
    store.add_project("p1", "Project One", key, allowed_origins=[base], allow_private_origins=True)
    wf = {
        "version": "1",
        "id": "write-wf",
        "name": "write-wf",
        "objective": "write",
        "risk": "write",
        "review_required": True,
        "actions": [
            {"id": "go", "kind": "navigate", "url": f"{base}/postcondition_fail"},
            {"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True},
        ],
    }
    store.create_workflow("p1", "write-wf", wf)
    unapproved = store.execution("p1", "write-wf", 1, {}, approved=False)
    repo = StoreJobRepository(store)

    async def run():
        async with async_playwright() as pw:
            async def browser():
                return await pw.chromium.launch()

            # JobWorker must NOT accept a global approved=True override.
            try:
                JobWorker(repo, browser, approved=True, allowed_origins={base}, allow_private_origins=True)  # type: ignore[call-arg]
                assert False, "JobWorker must not accept global approved override"
            except TypeError:
                pass
            worker = JobWorker(repo, browser)
            return await worker.run_once()

    try:
        res = asyncio.run(run())
        assert res is not None and res.status == "failed"
        persisted = store.get_execution("p1", unapproved["id"])
        assert persisted["status"] == "failed"
        assert persisted["approved"] is False
        assert persisted["approved_by"] is None
        assert persisted["approved_at"] is None
        assert _SecretTargetHandler.side_effect_hits == initial_side_effects

        # Approved API execution records who and when.
        client = TestClient(create_app(store))
        queued = client.post(
            "/v1/workflows/write-wf/versions/1/executions",
            headers=_headers("p1", key),
            json={"approved": True},
        )
        assert queued.status_code == 202
        body = queued.json()
        assert body["approved"] is True
        assert isinstance(body["approved_by"], str) and len(body["approved_by"]) > 0
        assert isinstance(body["approved_at"], str) and len(body["approved_at"]) > 0
    finally:
        server.shutdown()
        thread.join()
        store._conn.close()


def test_sec010_api_keys_are_hashed_min_length_and_empty_bearer_returns_401(tmp_path):
    db_path = tmp_path / "sec010.db"
    # Legacy SQLite DB with plaintext api_key should be migrated to hashed keys on Store init.
    legacy = sqlite3.connect(db_path)
    legacy.executescript(
        """
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, api_key TEXT NOT NULL UNIQUE);
        CREATE TABLE workflows (id TEXT NOT NULL, project_id TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(project_id,id,version));
        CREATE TABLE executions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, workflow_id TEXT NOT NULL, workflow_version INTEGER NOT NULL, status TEXT NOT NULL, inputs TEXT NOT NULL, outputs TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, finished_at TEXT);
        CREATE TABLE audit_events (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT, detail TEXT NOT NULL, created_at TEXT NOT NULL);
        """
    )
    legacy_key = "legacy-plaintext-key-123456"
    legacy.execute("INSERT INTO projects VALUES (?, ?, ?)", ("p_legacy", "Legacy", legacy_key))
    legacy.commit()
    legacy.close()

    store = Store(f"sqlite:///{db_path}")
    raw_rows = store._execute("SELECT * FROM projects WHERE id='p_legacy'").fetchall()
    assert legacy_key not in str(raw_rows)
    assert store.project("p_legacy", legacy_key) is True

    # Empty or short API keys must be rejected by add_project.
    for bad_key in ("", "   ", "short"):
        try:
            store.add_project(f"bad-{len(bad_key)}", "Bad", bad_key)
            assert False, f"add_project accepted invalid key {bad_key!r}"
        except ValueError:
            pass

    key = _valid_key("sec010")
    store.add_project("p1", "Project One", key)
    rows = store._execute("SELECT * FROM projects WHERE id='p1'").fetchall()
    assert key not in str(rows)

    client = TestClient(create_app(store))
    assert client.get("/v1/workflows", headers={"X-Project-ID": "p1", "Authorization": "Bearer "}).status_code == 401
    assert client.get("/v1/workflows", headers={"X-Project-ID": "p1", "Authorization": f"Bearer {key}"}).status_code == 200
    store._conn.close()


def test_sec011_jobs_handles_ipv6_origins_and_rejects_empty_userinfo(tmp_path):
    from workflowcapture.api.origins import normalize_origin

    assert normalize_origin("http://[::1]:18080") == "http://[::1]:18080"
    for bad in ("http://:@127.0.0.1:18080", "http://user@127.0.0.1:18080", "http://:pass@127.0.0.1:18080"):
        try:
            normalize_origin(bad)
            assert False, f"normalize_origin accepted userinfo URL {bad!r}"
        except ValueError:
            pass

    store = Store(f"sqlite:///{tmp_path / 'sec011.db'}")
    store.add_project("p1", "IPv6 Project", _valid_key("sec011"), allowed_origins=["http://[::1]:18080"], allow_private_origins=True)
    origins, allow_private = store.get_project_origins("p1")
    assert origins == {"http://[::1]:18080"}
    assert allow_private is True

    # JobWorker resolves bracketed IPv6 origins cleanly and rejects empty-userinfo navigate URLs.
    from workflowcapture.schema import Workflow

    repo = StoreJobRepository(store)

    async def _noop_browser():
        raise AssertionError("browser should not launch")

    worker = JobWorker(repo, _noop_browser)
    ipv6_wf = Workflow.model_validate(
        {
            "version": "1",
            "id": "ipv6-wf",
            "name": "ipv6-wf",
            "objective": "navigate ipv6",
            "risk": "read",
            "review_required": False,
            "actions": [{"id": "go", "kind": "navigate", "url": "http://[::1]:18080/page"}],
        }
    )
    assert worker._resolve_project_origins("p1", ipv6_wf) == {"http://[::1]:18080"}

    userinfo_wf = Workflow.model_validate(
        {
            "version": "1",
            "id": "userinfo-wf",
            "name": "userinfo-wf",
            "objective": "userinfo bypass",
            "risk": "read",
            "review_required": False,
            "actions": [{"id": "go", "kind": "navigate", "url": "http://:@[::1]:18080/page"}],
        }
    )
    try:
        worker._resolve_project_origins("p1", userinfo_wf)
        assert False, "JobWorker must reject empty-userinfo navigate URL"
    except ValueError:
        pass
    store._conn.close()


def test_sec016_patched_fastapi_and_starlette_versions():
    starlette_ver = Version(importlib.metadata.version("starlette"))
    fastapi_ver = Version(importlib.metadata.version("fastapi"))
    assert starlette_ver >= Version("1.3.1"), f"vulnerable starlette {starlette_ver}"
    assert fastapi_ver >= Version("0.150.0"), f"outdated fastapi {fastapi_ver}"
    pyproject_text = Path("pyproject.toml").read_text(encoding="utf-8")
    assert "0.115.12" not in pyproject_text


def test_sec018_mid_execution_side_effect_failure_persists_uncertain_and_durable_replay_state(tmp_path):
    server, thread, base = _local_server()
    db_path = tmp_path / "sec018.db"
    store = Store(f"sqlite:///{db_path}")
    store.add_project("p1", "Project One", _valid_key("sec018"), allowed_origins=[base], allow_private_origins=True)
    wf = {
        "version": "1",
        "id": "uncertain-wf",
        "name": "uncertain-wf",
        "objective": "side effect then fail postcondition",
        "risk": "write",
        "review_required": True,
        "actions": [
            {"id": "go", "kind": "navigate", "url": f"{base}/postcondition_fail"},
            {
                "id": "save",
                "kind": "click",
                "selectors": [{"kind": "css", "value": "#save"}],
                "side_effect": True,
                "postcondition": {
                    "kind": "visible",
                    "selectors": [{"kind": "css", "value": "#never-appears"}],
                },
                "timeout_ms": 200,
            },
        ],
    }
    store.create_workflow("p1", "uncertain-wf", wf)
    job = store.execution("p1", "uncertain-wf", 1, {}, approved=True)
    repo = StoreJobRepository(store)

    async def run():
        async with async_playwright() as pw:
            async def browser():
                return await pw.chromium.launch()

            worker = JobWorker(repo, browser)
            return await worker.run_once()

    try:
        asyncio.run(run())
        persisted = store.get_execution("p1", job["id"])
        assert persisted["status"] == "uncertain"
        assert store.can_dispatch_replay("p1", job["id"], "save", side_effect=True) is False
        store._conn.close()

        # Reopen database to verify replay state survives worker/store restart.
        reopened = Store(f"sqlite:///{db_path}")
        assert reopened.can_dispatch_replay("p1", job["id"], "save", side_effect=True) is False
        reopened.verify_replay_action("p1", job["id"], "save", applied=False)
        assert reopened.can_dispatch_replay("p1", job["id"], "save", side_effect=True) is True
        reopened._conn.close()
    finally:
        server.shutdown()
        thread.join()


def test_sec019_validation_errors_omit_input_and_execution_secrets_are_redacted(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'sec019.db'}")
    key = _valid_key("sec019")
    store.add_project("p1", "Project One", key)
    client = TestClient(create_app(store))

    # 1. RequestValidationError must not echo sensitive raw input values.
    bad = client.post(
        "/v1/recordings",
        headers=_headers("p1", key),
        json={"workflow": {"id": "secret-leak-probe-value-999"}},
    )
    assert bad.status_code == 422
    assert "secret-leak-probe-value-999" not in bad.text
    for err in bad.json()["errors"]:
        assert "input" not in err

    # 2. Execution inputs/outputs/audit containing sensitive keys are redacted on API reads.
    wf = {
        "version": "1",
        "id": "login-wf",
        "name": "login-wf",
        "objective": "use secret input",
        "parameters": {
            "username": {"type": "string", "required": True},
            "password": {"type": "string", "required": True},
            "api_token": {"type": "string", "required": True},
        },
        "actions": [{"id": "go", "kind": "navigate", "url": "https://example.test"}],
        "risk": "read",
        "review_required": False,
    }
    assert client.post("/v1/recordings", headers=_headers("p1", key), json={"workflow": wf}).status_code == 201
    queued = client.post(
        "/v1/workflows/login-wf/versions/1/executions",
        headers=_headers("p1", key),
        json={"inputs": {"username": "alice", "password": "SuperSecretPassword!", "api_token": "tok-secret-xyz"}},
    )
    assert queued.status_code == 202
    assert "SuperSecretPassword!" not in queued.text
    assert "tok-secret-xyz" not in queued.text
    assert queued.json()["inputs"]["username"] == "alice"
    assert queued.json()["inputs"]["password"] == "[REDACTED]"
    assert queued.json()["inputs"]["api_token"] == "[REDACTED]"

    fetched = client.get(f"/v1/executions/{queued.json()['id']}", headers=_headers("p1", key))
    assert fetched.status_code == 200
    assert "SuperSecretPassword!" not in fetched.text
    assert "tok-secret-xyz" not in fetched.text
    store._conn.close()


def test_postgres_security_migration_idle_claim_and_durable_replay():
    import os
    import uuid
    import pytest

    url = os.getenv("WORKFLOWCAPTURE_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("WORKFLOWCAPTURE_TEST_POSTGRES_URL is required")

    import psycopg
    from workflowcapture.api.postgres import PostgresStore, run_migrations

    # 1. Verify legacy PostgreSQL projects table with plaintext api_key is hashed by 006_security_hardening.sql
    schema = f"sec_mig_{uuid.uuid4().hex[:10]}"
    conn = psycopg.connect(url)
    try:
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path TO {schema}")
        conn.commit()
        migrations_dir = Path("infrastructure/api")
        pre_006 = sorted(p for p in migrations_dir.glob("[0-9][0-9][0-9]_*.sql") if not p.name.startswith("006_"))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
        for p in pre_006:
            conn.execute(p.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (p.name.split("_", 1)[0],))
            conn.commit()
        legacy_key = "legacy-pg-plaintext-key-12345"
        conn.execute("INSERT INTO projects(id, name, api_key) VALUES (%s, %s, %s)", ("p_old", "Old", legacy_key))
        conn.commit()

        # Apply 006 migration via run_migrations
        run_migrations(conn, migrations_dir)
        cols = [
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name='projects'",
                (schema,),
            ).fetchall()
        ]
        assert "api_key" not in cols
        assert "api_key_hash" in cols
        row = conn.execute("SELECT api_key_hash FROM projects WHERE id='p_old'").fetchone()
        assert row is not None and legacy_key not in row[0]

        pg_store = PostgresStore(connection=conn)
        assert pg_store.project("p_old", legacy_key) is True
        assert pg_store.project("p_old", "wrong-key-12345678") is False

        # 2. claim_next on empty queue must not leave Postgres IDLE in transaction (SEC-018)
        repo = StoreJobRepository(pg_store)
        assert repo.claim_next("worker-idle-check") is None
        assert conn.info.transaction_status.name == "IDLE"

        # 3. Durable replay state in Postgres
        pg_store.create_workflow(
            "p_old",
            "wf-pg",
            {
                "version": "1",
                "id": "wf-pg",
                "name": "wf-pg",
                "objective": "pg replay",
                "risk": "write",
                "review_required": True,
                "actions": [{"id": "save", "kind": "click", "selectors": [{"kind": "css", "value": "#save"}], "side_effect": True}],
            },
        )
        ex = pg_store.execution("p_old", "wf-pg", 1, {}, approved=True, approved_by="api-key:test")
        pg_store.record_replay_state("p_old", ex["id"], "save", side_effect=True, state="unresolved")
        assert pg_store.can_dispatch_replay("p_old", ex["id"], "save", side_effect=True) is False
        pg_store.verify_replay_action("p_old", ex["id"], "save", applied=False)
        assert pg_store.can_dispatch_replay("p_old", ex["id"], "save", side_effect=True) is True
    finally:
        conn.rollback()
        conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.commit()
        conn.close()

