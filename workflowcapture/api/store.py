"""Persistence for the API foundation.

SQLite is used for local tests and development. A PostgreSQL URL is accepted and
uses psycopg when installed by the deployment.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone  # noqa: F401 - kept for backward compatibility
from typing import Any

from ._persistence import (
    _DEFAULT_TIMEOUT_SECONDS,
    LifecycleStoreMixin,
    utc_now,
)
from .auth import hash_api_key

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    api_key_hash TEXT NOT NULL UNIQUE,
    allowed_origins TEXT NOT NULL DEFAULT '[]',
    allow_private_origins INTEGER NOT NULL DEFAULT 0,
    write_guard_exceptions TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS workflows (id TEXT NOT NULL, project_id TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(project_id,id,version));
CREATE TABLE IF NOT EXISTS executions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    workflow_version INTEGER NOT NULL,
    status TEXT NOT NULL,
    inputs TEXT NOT NULL,
    outputs TEXT NOT NULL,
    error TEXT,
    timeout_seconds INTEGER NOT NULL,
    approved INTEGER NOT NULL DEFAULT 0,
    approved_by TEXT,
    approved_at TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_events (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT, detail TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS raw_recordings (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, recording_id TEXT NOT NULL, version TEXT NOT NULL, name TEXT, event_count INTEGER NOT NULL, size_bytes INTEGER NOT NULL, recording TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS execution_events (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL, project_id TEXT NOT NULL, seq INTEGER NOT NULL, event_type TEXT NOT NULL, action_id TEXT, kind TEXT, status TEXT NOT NULL, error TEXT, detail TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, UNIQUE(execution_id, seq));
CREATE TABLE IF NOT EXISTS execution_replay_state (
    execution_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    action_id TEXT NOT NULL,
    side_effect INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (execution_id, action_id)
);
"""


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
            from .postgres import run_migrations

            run_migrations(self._conn)
            return

        self._conn.executescript(_SCHEMA)
        project_cols = {row[1] for row in self._conn.execute("PRAGMA table_info(projects)")}
        if "api_key" in project_cols:
            rows = self._conn.execute("SELECT id, name, api_key FROM projects").fetchall()
            self._conn.execute("ALTER TABLE projects RENAME TO projects_legacy")
            self._conn.execute(
                "CREATE TABLE projects ("
                "id TEXT PRIMARY KEY, "
                "name TEXT NOT NULL, "
                "api_key_hash TEXT NOT NULL UNIQUE, "
                "allowed_origins TEXT NOT NULL DEFAULT '[]', "
                "allow_private_origins INTEGER NOT NULL DEFAULT 0, "
                "write_guard_exceptions TEXT NOT NULL DEFAULT '[]')"
            )
            for pid, name, raw_key in rows:
                self._conn.execute(
                    "INSERT INTO projects(id, name, api_key_hash, allowed_origins, allow_private_origins, write_guard_exceptions) "
                    "VALUES (?, ?, ?, '[]', 0, '[]')",
                    (pid, name, hash_api_key(str(raw_key))),
                )
            self._conn.execute("DROP TABLE projects_legacy")
        else:
            if "allowed_origins" not in project_cols:
                self._conn.execute("ALTER TABLE projects ADD COLUMN allowed_origins TEXT NOT NULL DEFAULT '[]'")
            if "allow_private_origins" not in project_cols:
                self._conn.execute("ALTER TABLE projects ADD COLUMN allow_private_origins INTEGER NOT NULL DEFAULT 0")
            if "write_guard_exceptions" not in project_cols:
                self._conn.execute("ALTER TABLE projects ADD COLUMN write_guard_exceptions TEXT NOT NULL DEFAULT '[]'")

        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(executions)")}
        if "timeout_seconds" not in columns:
            self._conn.execute(
                f"ALTER TABLE executions ADD COLUMN timeout_seconds INTEGER NOT NULL DEFAULT {_DEFAULT_TIMEOUT_SECONDS}"
            )
        if "approved" not in columns:
            self._conn.execute("ALTER TABLE executions ADD COLUMN approved INTEGER NOT NULL DEFAULT 0")
        if "approved_by" not in columns:
            self._conn.execute("ALTER TABLE executions ADD COLUMN approved_by TEXT")
        if "approved_at" not in columns:
            self._conn.execute("ALTER TABLE executions ADD COLUMN approved_at TEXT")
        self._conn.commit()

    def _execute(self, sql: str, args: tuple[Any, ...] = ()):
        if self._postgres:
            sql = sql.replace("?", "%s")
        return self._conn.execute(sql, args)

    def create_workflow(self, project_id: str, workflow_id: str, definition: dict[str, Any]) -> dict[str, Any]:
        row = self._execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM workflows WHERE project_id=? AND id=?",
            (project_id, workflow_id),
        ).fetchone()
        version = int(row[0])
        created = _now()
        self._execute(
            "INSERT INTO workflows VALUES (?, ?, ?, ?, ?)",
            (workflow_id, project_id, version, json.dumps(definition), created),
        )
        self._conn.commit()
        return {"id": workflow_id, "version": version, "definition": definition, "created_at": created}
