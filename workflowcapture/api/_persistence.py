"""Shared persistence query and row-mapping helpers for SQLite and PostgreSQL stores."""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from typing import Any


def utc_now() -> datetime:
    """Return the current UTC timestamp."""
    return datetime.now(timezone.utc)


def decode_json(value: Any) -> Any:
    """Decode JSON text returned by SQLite while passing through native JSONB dicts."""
    return json.loads(value) if isinstance(value, str) else value


def format_timestamp(value: Any) -> Any:
    """Convert date/datetime objects to ISO-8601 strings."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def row_to_workflow(row: tuple[Any, ...]) -> dict[str, Any]:
    """Map a workflows query row to the API dictionary shape."""
    return {
        "id": row[0],
        "version": row[1],
        "definition": decode_json(row[2]),
        "created_at": format_timestamp(row[3]),
    }


def row_to_raw_recording(row: tuple[Any, ...]) -> dict[str, Any]:
    """Map a raw_recordings query row to the API dictionary shape."""
    return {
        "id": str(row[0]),
        "recording_id": row[1],
        "version": row[2],
        "name": row[3],
        "event_count": int(row[4]),
        "size_bytes": int(row[5]),
        "recording": decode_json(row[6]),
        "created_at": format_timestamp(row[7]),
    }


def row_to_execution_event(row: tuple[Any, ...]) -> dict[str, Any]:
    """Map an execution_events query row to the API dictionary shape."""
    return {
        "id": str(row[0]),
        "seq": int(row[1]),
        "event_type": row[2],
        "action_id": row[3],
        "kind": row[4],
        "status": row[5],
        "error": row[6],
        "detail": decode_json(row[7]) or {},
        "created_at": format_timestamp(row[8]),
    }


def row_to_execution(row: tuple[Any, ...], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Map an executions query row and its ordered events to the API dictionary shape."""
    return {
        "id": str(row[0]),
        "workflow_id": row[1],
        "workflow_version": int(row[2]),
        "status": row[3],
        "inputs": decode_json(row[4]),
        "outputs": decode_json(row[5]),
        "error": row[6],
        "timeout_seconds": int(row[7]),
        "approved": bool(row[8]),
        "created_at": format_timestamp(row[9]),
        "finished_at": format_timestamp(row[10]),
        "events": events,
    }


class LifecycleStoreMixin:
    """Shared lifecycle persistence methods using `_execute`, `_conn`, and `_postgres`."""

    _conn: Any
    _postgres: bool

    def _execute(self, sql: str, args: tuple[Any, ...] = ()):  # pragma: no cover - implemented on Store
        raise NotImplementedError

    def _ts(self, dt: datetime) -> Any:
        return dt if self._postgres else dt.isoformat()

    def create_raw_recording(
        self,
        project_id: str,
        recording_id: str,
        version: str,
        name: str | None,
        event_count: int,
        size_bytes: int,
        recording: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist a validated, redacted raw recording scoped to a project."""
        record_id = str(uuid.uuid4())
        created = utc_now()
        self._execute(
            "INSERT INTO raw_recordings(id, project_id, recording_id, version, name, event_count, size_bytes, recording, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record_id,
                project_id,
                recording_id,
                version,
                name,
                event_count,
                size_bytes,
                json.dumps(recording),
                self._ts(created),
            ),
        )
        self._conn.commit()
        return {
            "id": record_id,
            "recording_id": recording_id,
            "version": version,
            "name": name,
            "event_count": event_count,
            "size_bytes": size_bytes,
            "recording": recording,
            "created_at": created.isoformat(),
        }

    def list_raw_recordings(self, project_id: str, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """List raw recordings for a project, newest first."""
        rows = self._execute(
            "SELECT id, recording_id, version, name, event_count, size_bytes, recording, created_at "
            "FROM raw_recordings WHERE project_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (project_id, limit, offset),
        ).fetchall()
        return [row_to_raw_recording(r) for r in rows]

    def get_raw_recording(self, project_id: str, raw_id: str) -> dict[str, Any] | None:
        """Fetch a single raw recording scoped to a project."""
        try:
            if self._postgres:
                uuid.UUID(raw_id)
        except ValueError:
            return None
        row = self._execute(
            "SELECT id, recording_id, version, name, event_count, size_bytes, recording, created_at "
            "FROM raw_recordings WHERE project_id=? AND id=?",
            (project_id, raw_id),
        ).fetchone()
        return None if row is None else row_to_raw_recording(row)

    def list_workflow_versions(self, project_id: str, workflow_id: str) -> list[dict[str, Any]]:
        """List all saved versions of a workflow within a project."""
        rows = self._execute(
            "SELECT id, version, definition, created_at FROM workflows "
            "WHERE project_id=? AND id=? ORDER BY version ASC",
            (project_id, workflow_id),
        ).fetchall()
        return [row_to_workflow(r) for r in rows]

    def _insert_execution_event(
        self,
        project_id: str,
        execution_id: str,
        event_type: str,
        status: str,
        *,
        action_id: str | None = None,
        kind: str | None = None,
        error: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._postgres:
            self._execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(?, 0))",
                (f"exec:{execution_id}",),
            )
        seq = int(
            self._execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM execution_events WHERE execution_id=?",
                (execution_id,),
            ).fetchone()[0]
        )
        event_id = str(uuid.uuid4())
        created = utc_now()
        payload = dict(detail or {})
        self._execute(
            "INSERT INTO execution_events(id, execution_id, project_id, seq, event_type, action_id, kind, status, error, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                execution_id,
                project_id,
                seq,
                event_type,
                action_id,
                kind,
                status,
                error,
                json.dumps(payload),
                self._ts(created),
            ),
        )
        return {
            "id": event_id,
            "seq": seq,
            "event_type": event_type,
            "action_id": action_id,
            "kind": kind,
            "status": status,
            "error": error,
            "detail": payload,
            "created_at": created.isoformat(),
        }

    def append_execution_event(
        self,
        project_id: str,
        execution_id: str,
        event_type: str,
        status: str,
        *,
        action_id: str | None = None,
        kind: str | None = None,
        error: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist and commit a single execution event."""
        event = self._insert_execution_event(
            project_id,
            execution_id,
            event_type,
            status,
            action_id=action_id,
            kind=kind,
            error=error,
            detail=detail,
        )
        self._conn.commit()
        return event

    def list_execution_events(self, project_id: str, execution_id: str) -> list[dict[str, Any]]:
        """List ordered events for an execution scoped to a project."""
        try:
            if self._postgres:
                uuid.UUID(execution_id)
        except ValueError:
            return []
        rows = self._execute(
            "SELECT id, seq, event_type, action_id, kind, status, error, detail, created_at "
            "FROM execution_events WHERE project_id=? AND execution_id=? ORDER BY seq ASC",
            (project_id, execution_id),
        ).fetchall()
        return [row_to_execution_event(r) for r in rows]

    def _events_for_executions(self, project_id: str, execution_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not execution_ids:
            return {}
        placeholders = ", ".join("?" for _ in execution_ids)
        rows = self._execute(
            f"SELECT execution_id, id, seq, event_type, action_id, kind, status, error, detail, created_at "
            f"FROM execution_events WHERE project_id=? AND execution_id IN ({placeholders}) ORDER BY seq ASC",
            (project_id, *execution_ids),
        ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {eid: [] for eid in execution_ids}
        for row in rows:
            grouped.setdefault(str(row[0]), []).append(row_to_execution_event(row[1:]))
        return grouped

    def list_executions(
        self,
        project_id: str,
        *,
        workflow_id: str | None = None,
        workflow_version: int | None = None,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List and filter executions for a project, newest first, including events."""
        clauses = ["project_id=?"]
        args: list[Any] = [project_id]
        if workflow_id is not None:
            clauses.append("workflow_id=?")
            args.append(workflow_id)
        if workflow_version is not None:
            clauses.append("workflow_version=?")
            args.append(workflow_version)
        if status is not None:
            clauses.append("status=?")
            args.append(status)
        where = " AND ".join(clauses)
        args.extend([limit, offset])
        rows = self._execute(
            f"SELECT id, workflow_id, workflow_version, status, inputs, outputs, error, "
            f"timeout_seconds, approved, created_at, finished_at "
            f"FROM executions WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple(args),
        ).fetchall()
        events_by_id = self._events_for_executions(project_id, [str(r[0]) for r in rows])
        return [row_to_execution(r, events_by_id.get(str(r[0]), [])) for r in rows]
