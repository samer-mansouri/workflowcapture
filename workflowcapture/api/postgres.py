"""PostgreSQL persistence adapter for the API store interface."""
from __future__ import annotations

import json
import os
from datetime import date, datetime  # noqa: F401 - kept for backward compatibility
from pathlib import Path
from typing import Any

from ._persistence import (
    LifecycleStoreMixin,
    decode_json,
    format_timestamp,
    utc_now,
)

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
    connection.commit()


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

    def create_workflow(self, project_id: str, workflow_id: str, definition: dict[str, Any]) -> dict[str, Any]:
        # The lock serializes MAX(version)+1 for this logical workflow across connections.
        lock_key = f"{len(project_id)}:{project_id}:{len(workflow_id)}:{workflow_id}"
        self._execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (lock_key,),
        )
        version = self._execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM workflows "
            "WHERE project_id=%s AND id=%s",
            (project_id, workflow_id),
        ).fetchone()[0]
        created = _now()
        self._execute(
            "INSERT INTO workflows(id, project_id, version, definition, created_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (workflow_id, project_id, version, json.dumps(definition), created),
        )
        self._conn.commit()
        return {"id": workflow_id, "version": version, "definition": definition, "created_at": created.isoformat()}

    def close(self) -> None:
        self._conn.close()


Postgres = PostgresStore
Store = PostgresStore

__all__ = ["PostgresStore", "Postgres", "Store", "run_migrations"]
