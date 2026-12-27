"""PostgreSQL persistence adapter for the API store interface."""
from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime  # noqa: F401 - kept for backward compatibility
from pathlib import Path
from typing import Any

from ._persistence import (
    LifecycleStoreMixin,
    decode_json,
    format_timestamp,
    row_to_execution,
    row_to_workflow,
    utc_now,
)

_DEFAULT_TIMEOUT_SECONDS = 300
_MIGRATIONS = Path(__file__).resolve().parents[2] / "infrastructure" / "api"


def _now() -> datetime:
    return utc_now()


def _json(value: Any) -> Any:
    return decode_json(value)


def _text(value: Any) -> Any:
    return format_timestamp(value)


def run_migrations(connection: Any, directory: Path | None = None) -> None:
    """Apply each SQL migration once, with each migration in its own transaction."""
    migration_dir = directory or _MIGRATIONS
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    connection.commit()
    files = sorted(migration_dir.glob("[0-9][0-9][0-9]_*.sql"))
    for path in files:
        version = path.name.split("_", 1)[0]
        applied = connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = %s", (version,)
        ).fetchone()
        if applied:
            continue
        try:
            connection.execute(path.read_text(encoding="utf-8"))
            connection.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (version,))
            connection.commit()
        except Exception:
            connection.rollback()
            raise


class PostgresStore(LifecycleStoreMixin):
    """Persistent PostgreSQL implementation of the API Store interface."""

    def __init__(self, url: str | None = None, connection: Any | None = None):
        if connection is None:
            try:
                import psycopg
            except ImportError as exc:
                raise RuntimeError("PostgreSQL storage requires psycopg") from exc
            connection = psycopg.connect(url or os.environ["WORKFLOWCAPTURE_DATABASE_URL"])
        self._conn = connection
        self._postgres = True
        self.url = url or os.getenv("WORKFLOWCAPTURE_DATABASE_URL")
        self._init()

    def _init(self) -> None:
        run_migrations(self._conn)

    def _execute(self, sql: str, args: tuple[Any, ...] = ()):
        return self._conn.execute(sql.replace("?", "%s"), args)

    def add_project(self, project_id: str, name: str, api_key: str) -> None:
        self._execute("INSERT INTO projects VALUES (%s, %s, %s)", (project_id, name, api_key))
        self._conn.commit()

    def project(self, project_id: str, api_key: str) -> bool:
        return self._execute(
            "SELECT 1 FROM projects WHERE id=%s AND api_key=%s", (project_id, api_key)
        ).fetchone() is not None

    def create_workflow(self, project_id: str, workflow_id: str, definition: dict[str, Any]) -> dict[str, Any]:
        # The lock serializes MAX(version)+1 for this logical workflow across connections.
        lock_key = f"{len(project_id)}:{project_id}:{len(workflow_id)}:{workflow_id}"
        self._execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (lock_key,),
        )
        version = self._execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM workflows "
            "WHERE project_id=%s AND id=%s", (project_id, workflow_id)
        ).fetchone()[0]
        created = _now()
        self._execute(
            "INSERT INTO workflows(id, project_id, version, definition, created_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (workflow_id, project_id, version, json.dumps(definition), created),
        )
        self._conn.commit()
        return {"id": workflow_id, "version": version, "definition": definition, "created_at": created.isoformat()}

    def list_workflows(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT id, version, definition, created_at FROM workflows "
            "WHERE project_id=%s ORDER BY id, version", (project_id,)
        ).fetchall()
        return [row_to_workflow(r) for r in rows]

    def get_workflow(self, project_id: str, workflow_id: str, version: int) -> dict[str, Any] | None:
        row = self._execute(
            "SELECT id, version, definition, created_at FROM workflows "
            "WHERE project_id=%s AND id=%s AND version=%s", (project_id, workflow_id, version)
        ).fetchone()
        return None if row is None else row_to_workflow(row)

    def get_execution(self, project_id: str, execution_id: str) -> dict[str, Any] | None:
        try:
            uuid.UUID(execution_id)
        except ValueError:
            return None
        row = self._execute(
            "SELECT id, workflow_id, workflow_version, status, inputs, outputs, error, "
            "timeout_seconds, approved, created_at, finished_at FROM executions "
            "WHERE project_id=%s AND id=%s", (project_id, execution_id)
        ).fetchone()
        if row is None:
            return None
        events = self.list_execution_events(project_id, execution_id)
        return row_to_execution(row, events)

    def audit_events(self, project_id: str, limit: int) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT id, actor, action, resource_type, resource_id, detail, created_at "
            "FROM audit_events WHERE project_id=%s ORDER BY created_at DESC LIMIT %s", (project_id, limit)
        ).fetchall()
        return [
            {"id": str(r[0]), "actor": r[1], "action": r[2], "resource_type": r[3],
             "resource_id": r[4], "detail": _json(r[5]), "created_at": _text(r[6])}
            for r in rows
        ]

    def execution(self, project_id: str, workflow_id: str, version: int, inputs: dict[str, Any], timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS, approved: bool = False) -> dict[str, Any]:
        exec_id = str(uuid.uuid4())
        created = _now()
        item = {
            "id": exec_id, "project_id": project_id, "workflow_id": workflow_id,
            "workflow_version": version, "status": "queued", "inputs": inputs, "outputs": {},
            "error": None, "timeout_seconds": timeout_seconds, "approved": bool(approved),
            "created_at": created, "finished_at": None,
        }
        self._execute(
            "INSERT INTO executions(id, project_id, workflow_id, workflow_version, status, inputs, outputs, "
            "error, timeout_seconds, approved, created_at, finished_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (exec_id, project_id, workflow_id, version, "queued", json.dumps(inputs), json.dumps({}),
             None, timeout_seconds, approved, created, None),
        )
        initial_event = self._insert_execution_event(
            project_id,
            exec_id,
            "execution",
            "queued",
            detail={"workflow_version": version, "approved": bool(approved)},
        )
        self._conn.commit()
        item["created_at"] = created.isoformat()
        item["events"] = [initial_event]
        return item

    def audit(self, project_id: str, actor: str, action: str, resource_type: str, resource_id: str | None, detail: dict[str, Any]) -> None:
        self._execute(
            "INSERT INTO audit_events(id, project_id, actor, action, resource_type, resource_id, detail, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (str(uuid.uuid4()), project_id, actor, action, resource_type, resource_id, json.dumps(detail), _now()),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


Postgres = PostgresStore
Store = PostgresStore

__all__ = ["PostgresStore", "Postgres", "Store", "run_migrations"]
