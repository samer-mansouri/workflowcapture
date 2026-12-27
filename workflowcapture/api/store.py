"""Persistence for the API foundation.

SQLite is used for local tests and development. A PostgreSQL URL is accepted and
uses psycopg when installed by the deployment.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone  # noqa: F401 - kept for backward compatibility
from typing import Any

from ._persistence import (
    LifecycleStoreMixin,
    row_to_execution,
    row_to_workflow,
    utc_now,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, api_key TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS workflows (id TEXT NOT NULL, project_id TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(project_id,id,version));
CREATE TABLE IF NOT EXISTS executions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, workflow_id TEXT NOT NULL, workflow_version INTEGER NOT NULL, status TEXT NOT NULL, inputs TEXT NOT NULL, outputs TEXT NOT NULL, error TEXT, timeout_seconds INTEGER NOT NULL, approved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE IF NOT EXISTS audit_events (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT, detail TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS raw_recordings (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, recording_id TEXT NOT NULL, version TEXT NOT NULL, name TEXT, event_count INTEGER NOT NULL, size_bytes INTEGER NOT NULL, recording TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS execution_events (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL, project_id TEXT NOT NULL, seq INTEGER NOT NULL, event_type TEXT NOT NULL, action_id TEXT, kind TEXT, status TEXT NOT NULL, error TEXT, detail TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, UNIQUE(execution_id, seq));
"""

_DEFAULT_TIMEOUT_SECONDS = 300


def _now() -> str:
    return utc_now().isoformat()


class Store(LifecycleStoreMixin):
    def __init__(self, url: str | None = None):
        self.url = url or os.getenv("WORKFLOWCAPTURE_DATABASE_URL", "sqlite:///workflowcapture.db")
        if not self.url.startswith("sqlite:///"):
            try:
                import psycopg
            except ImportError as exc:
                raise RuntimeError("PostgreSQL storage requires psycopg") from exc
            self._conn = psycopg.connect(self.url)
            self._postgres = True
        else:
            self._conn = sqlite3.connect(self.url.removeprefix("sqlite:///"), check_same_thread=False)
            self._postgres = False
        self._init()

    def _init(self) -> None:
        if self._postgres:
            self._conn.execute(_SCHEMA.replace(";\n", ";\n"))
            self._conn.execute(
                "ALTER TABLE executions ADD COLUMN IF NOT EXISTS approved BOOLEAN NOT NULL DEFAULT FALSE"
            )
        else:
            self._conn.executescript(_SCHEMA)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(executions)")}
            if "timeout_seconds" not in columns:
                self._conn.execute(
                    f"ALTER TABLE executions ADD COLUMN timeout_seconds INTEGER NOT NULL DEFAULT {_DEFAULT_TIMEOUT_SECONDS}"
                )
            if "approved" not in columns:
                self._conn.execute("ALTER TABLE executions ADD COLUMN approved INTEGER NOT NULL DEFAULT 0")
        self._conn.commit()

    def _execute(self, sql: str, args: tuple[Any, ...] = ()):
        if self._postgres:
            sql = sql.replace("?", "%s")
        return self._conn.execute(sql, args)

    def add_project(self, project_id: str, name: str, api_key: str) -> None:
        self._execute("INSERT INTO projects VALUES (?, ?, ?)", (project_id, name, api_key))
        self._conn.commit()

    def project(self, project_id: str, api_key: str) -> bool:
        return self._execute("SELECT 1 FROM projects WHERE id=? AND api_key=?", (project_id, api_key)).fetchone() is not None

    def create_workflow(self, project_id: str, workflow_id: str, definition: dict[str, Any]) -> dict[str, Any]:
        row = self._execute("SELECT COALESCE(MAX(version), 0) + 1 FROM workflows WHERE project_id=? AND id=?", (project_id, workflow_id)).fetchone()
        version = int(row[0])
        created = _now()
        self._execute("INSERT INTO workflows VALUES (?, ?, ?, ?, ?)", (workflow_id, project_id, version, json.dumps(definition), created))
        self._conn.commit()
        return {"id": workflow_id, "version": version, "definition": definition, "created_at": created}

    def list_workflows(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._execute("SELECT id, version, definition, created_at FROM workflows WHERE project_id=? ORDER BY id, version", (project_id,)).fetchall()
        return [row_to_workflow(r) for r in rows]

    def get_workflow(self, project_id: str, workflow_id: str, version: int) -> dict[str, Any] | None:
        row = self._execute("SELECT id, version, definition, created_at FROM workflows WHERE project_id=? AND id=? AND version=?", (project_id, workflow_id, version)).fetchone()
        return None if row is None else row_to_workflow(row)

    def get_execution(self, project_id: str, execution_id: str) -> dict[str, Any] | None:
        try:
            if self._postgres:
                uuid.UUID(execution_id)
        except ValueError:
            return None
        row = self._execute(
            "SELECT id, workflow_id, workflow_version, status, inputs, outputs, error, timeout_seconds, approved, created_at, finished_at "
            "FROM executions WHERE project_id=? AND id=?",
            (project_id, execution_id),
        ).fetchone()
        if row is None:
            return None
        events = self.list_execution_events(project_id, execution_id)
        return row_to_execution(row, events)

    def audit_events(self, project_id: str, limit: int) -> list[dict[str, Any]]:
        rows = self._execute("SELECT id, actor, action, resource_type, resource_id, detail, created_at FROM audit_events WHERE project_id=? ORDER BY created_at DESC LIMIT ?", (project_id, limit)).fetchall()
        return [{"id": r[0], "actor": r[1], "action": r[2], "resource_type": r[3], "resource_id": r[4], "detail": json.loads(r[5]), "created_at": r[6]} for r in rows]

    def execution(self, project_id: str, workflow_id: str, version: int, inputs: dict[str, Any], timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS, approved: bool = False) -> dict[str, Any]:
        exec_id = str(uuid.uuid4())
        created = _now()
        self._execute(
            "INSERT INTO executions (id, project_id, workflow_id, workflow_version, status, inputs, outputs, error, timeout_seconds, approved, created_at, finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (exec_id, project_id, workflow_id, version, "queued", json.dumps(inputs), "{}", None, timeout_seconds, approved, created, None),
        )
        initial_event = self._insert_execution_event(
            project_id,
            exec_id,
            "execution",
            "queued",
            detail={"workflow_version": version, "approved": bool(approved)},
        )
        self._conn.commit()
        return {
            "id": exec_id,
            "project_id": project_id,
            "workflow_id": workflow_id,
            "workflow_version": version,
            "status": "queued",
            "inputs": inputs,
            "outputs": {},
            "error": None,
            "timeout_seconds": timeout_seconds,
            "approved": bool(approved),
            "created_at": created,
            "finished_at": None,
            "events": [initial_event],
        }

    def audit(self, project_id: str, actor: str, action: str, resource_type: str, resource_id: str | None, detail: dict[str, Any]) -> None:
        self._execute("INSERT INTO audit_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (str(uuid.uuid4()), project_id, actor, action, resource_type, resource_id, json.dumps(detail), _now()))
        self._conn.commit()
