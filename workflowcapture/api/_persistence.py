"""Shared persistence query and row-mapping helpers for SQLite and PostgreSQL stores."""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import date, datetime, timezone
from typing import Any

from .auth import dummy_verify, hash_api_key, validate_new_api_key, verify_api_key
from .origins import validate_allowed_origins, validate_write_guard_exceptions
from .redaction import redact_mapping

_DEFAULT_TIMEOUT_SECONDS = 300
_REPLAY_STATES = {"completed", "unresolved", "verified_not_applied", "verified_applied"}
_BLOCKING_REPLAY_STATES = {"completed", "unresolved", "verified_applied"}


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
        "detail": redact_mapping(decode_json(row[7]) or {}),
        "created_at": format_timestamp(row[8]),
    }


def row_to_execution(row: tuple[Any, ...], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Map an executions query row and its ordered events to the API dictionary shape."""
    return {
        "id": str(row[0]),
        "workflow_id": row[1],
        "workflow_version": int(row[2]),
        "status": row[3],
        "inputs": redact_mapping(decode_json(row[4])),
        "outputs": redact_mapping(decode_json(row[5])),
        "error": row[6],
        "timeout_seconds": int(row[7]),
        "approved": bool(row[8]),
        "approved_by": row[9],
        "approved_at": format_timestamp(row[10]),
        "created_at": format_timestamp(row[11]),
        "finished_at": format_timestamp(row[12]),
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

    def _bool(self, value: bool) -> Any:
        return bool(value) if self._postgres else int(bool(value))

    def _valid_uuid(self, value: str) -> bool:
        if not self._postgres:
            return True
        try:
            uuid.UUID(value)
            return True
        except ValueError:
            return False

    def add_project(
        self,
        project_id: str,
        name: str,
        api_key: str,
        *,
        allowed_origins: Iterable[str] | None = None,
        allow_private_origins: bool = False,
        write_guard_exceptions: Iterable[str] | None = None,
    ) -> None:
        """Create a project with a hashed API key and optional operator origin allowlist."""
        validated_key = validate_new_api_key(api_key)
        origins = (
            sorted(validate_allowed_origins(allowed_origins, allow_private_origins=allow_private_origins))
            if allowed_origins is not None
            else []
        )
        exceptions = (
            sorted(
                validate_write_guard_exceptions(
                    write_guard_exceptions,
                    allowed_origins=set(origins) if origins else None,
                )
            )
            if write_guard_exceptions is not None
            else []
        )
        key_hash = hash_api_key(validated_key)
        self._execute(
            "INSERT INTO projects(id, name, api_key_hash, allowed_origins, allow_private_origins, write_guard_exceptions) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                project_id,
                name,
                key_hash,
                json.dumps(origins),
                self._bool(allow_private_origins),
                json.dumps(exceptions),
            ),
        )
        self._conn.commit()

    def project(self, project_id: str, api_key: str) -> bool:
        """Verify project credentials in constant time without SQL plaintext comparison."""
        if not project_id or not api_key:
            return False
        row = self._execute(
            "SELECT api_key_hash FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if row is None:
            dummy_verify(api_key)
            return False
        return verify_api_key(api_key, str(row[0]))

    def set_project_origins(
        self,
        project_id: str,
        allowed_origins: Iterable[str],
        *,
        allow_private_origins: bool = False,
    ) -> set[str]:
        """Set explicit operator-configured allowed origins for a project."""
        if self._execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise KeyError(f"unknown project: {project_id}")
        validated = validate_allowed_origins(allowed_origins, allow_private_origins=allow_private_origins)
        self._execute(
            "UPDATE projects SET allowed_origins=?, allow_private_origins=? WHERE id=?",
            (json.dumps(sorted(validated)), self._bool(allow_private_origins), project_id),
        )
        self._conn.commit()
        return validated

    def get_project_origins(self, project_id: str) -> tuple[set[str], bool]:
        """Return (allowed_origins, allow_private_origins) configured for a project."""
        row = self._execute(
            "SELECT allowed_origins, allow_private_origins FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if row is None:
            return set(), False
        raw = decode_json(row[0]) or []
        return {str(v) for v in raw}, bool(row[1])

    def set_project_write_guard_exceptions(self, project_id: str, exceptions: Iterable[str]) -> set[str]:
        """Set explicit read-only/login endpoint exceptions for unapproved project runs."""
        row = self._execute(
            "SELECT allowed_origins FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown project: {project_id}")
        origins = {str(v) for v in (decode_json(row[0]) or [])}
        if not origins:
            raise ValueError("allowed_origins must be configured before write_guard_exceptions")
        validated = validate_write_guard_exceptions(exceptions, allowed_origins=origins)
        self._execute(
            "UPDATE projects SET write_guard_exceptions=? WHERE id=?",
            (json.dumps(sorted(validated)), project_id),
        )
        self._conn.commit()
        return validated

    def get_project_write_guard_exceptions(self, project_id: str) -> set[str]:
        """Return operator-configured narrow write-guard exceptions for a project."""
        row = self._execute(
            "SELECT write_guard_exceptions FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if row is None:
            return set()
        raw = decode_json(row[0]) or []
        return {str(v) for v in raw}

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
        if not self._valid_uuid(raw_id):
            return None
        row = self._execute(
            "SELECT id, recording_id, version, name, event_count, size_bytes, recording, created_at "
            "FROM raw_recordings WHERE project_id=? AND id=?",
            (project_id, raw_id),
        ).fetchone()
        return None if row is None else row_to_raw_recording(row)

    def list_workflows(self, project_id: str) -> list[dict[str, Any]]:
        """List all saved workflow versions in a project."""
        rows = self._execute(
            "SELECT id, version, definition, created_at FROM workflows WHERE project_id=? ORDER BY id, version",
            (project_id,),
        ).fetchall()
        return [row_to_workflow(r) for r in rows]

    def get_workflow(self, project_id: str, workflow_id: str, version: int) -> dict[str, Any] | None:
        """Fetch a single workflow version scoped to a project."""
        row = self._execute(
            "SELECT id, version, definition, created_at FROM workflows WHERE project_id=? AND id=? AND version=?",
            (project_id, workflow_id, version),
        ).fetchone()
        return None if row is None else row_to_workflow(row)

    def list_workflow_versions(self, project_id: str, workflow_id: str) -> list[dict[str, Any]]:
        """List all saved versions of a workflow within a project."""
        rows = self._execute(
            "SELECT id, version, definition, created_at FROM workflows "
            "WHERE project_id=? AND id=? ORDER BY version ASC",
            (project_id, workflow_id),
        ).fetchall()
        return [row_to_workflow(r) for r in rows]

    def execution(
        self,
        project_id: str,
        workflow_id: str,
        version: int,
        inputs: dict[str, Any],
        timeout_seconds: int = _DEFAULT_TIMEOUT_SECONDS,
        approved: bool = False,
        *,
        approved_by: str | None = None,
        approved_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Queue a workflow execution and record per-execution approval metadata."""
        exec_id = str(uuid.uuid4())
        created = utc_now()
        who = (approved_by or "operator") if approved else None
        when_dt = (approved_at or created) if approved else None
        when_str = when_dt.isoformat() if when_dt is not None else None
        self._execute(
            "INSERT INTO executions (id, project_id, workflow_id, workflow_version, status, inputs, outputs, error, "
            "timeout_seconds, approved, approved_by, approved_at, created_at, finished_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                exec_id,
                project_id,
                workflow_id,
                version,
                "queued",
                json.dumps(inputs),
                "{}",
                None,
                timeout_seconds,
                self._bool(approved),
                who,
                self._ts(when_dt) if when_dt is not None else None,
                self._ts(created),
                None,
            ),
        )
        initial_event = self._insert_execution_event(
            project_id,
            exec_id,
            "execution",
            "queued",
            detail={
                "workflow_version": version,
                "approved": bool(approved),
                "approved_by": who,
                "approved_at": when_str,
            },
        )
        self._conn.commit()
        return {
            "id": exec_id,
            "project_id": project_id,
            "workflow_id": workflow_id,
            "workflow_version": version,
            "status": "queued",
            "inputs": redact_mapping(inputs),
            "outputs": {},
            "error": None,
            "timeout_seconds": timeout_seconds,
            "approved": bool(approved),
            "approved_by": who,
            "approved_at": when_str,
            "created_at": created.isoformat(),
            "finished_at": None,
            "events": [initial_event],
        }

    def approve_execution(self, project_id: str, execution_id: str, approved_by: str) -> dict[str, Any] | None:
        """Record per-execution approval (who and when) for a queued execution."""
        if not approved_by or not approved_by.strip():
            raise ValueError("approved_by must be non-empty")
        if not self._valid_uuid(execution_id):
            return None
        when_dt = utc_now()
        changed = self._execute(
            "UPDATE executions SET approved=?, approved_by=?, approved_at=? "
            "WHERE project_id=? AND id=? AND status='queued'",
            (self._bool(True), approved_by, self._ts(when_dt), project_id, execution_id),
        ).rowcount
        if changed != 1:
            self._conn.commit()
            return None
        self._insert_execution_event(
            project_id,
            execution_id,
            "execution",
            "approved",
            detail={"approved": True, "approved_by": approved_by, "approved_at": when_dt.isoformat()},
        )
        self._conn.commit()
        return self.get_execution(project_id, execution_id)

    def get_execution(self, project_id: str, execution_id: str) -> dict[str, Any] | None:
        """Fetch a single execution scoped to a project with redacted inputs/outputs."""
        if not self._valid_uuid(execution_id):
            return None
        row = self._execute(
            "SELECT id, workflow_id, workflow_version, status, inputs, outputs, error, "
            "timeout_seconds, approved, approved_by, approved_at, created_at, finished_at "
            "FROM executions WHERE project_id=? AND id=?",
            (project_id, execution_id),
        ).fetchone()
        if row is None:
            return None
        events = self.list_execution_events(project_id, execution_id)
        return row_to_execution(row, events)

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
        payload = redact_mapping(dict(detail or {}))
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
        if not self._valid_uuid(execution_id):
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
            f"timeout_seconds, approved, approved_by, approved_at, created_at, finished_at "
            f"FROM executions WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple(args),
        ).fetchall()
        events_by_id = self._events_for_executions(project_id, [str(r[0]) for r in rows])
        return [row_to_execution(r, events_by_id.get(str(r[0]), [])) for r in rows]

    def audit(
        self,
        project_id: str,
        actor: str,
        action: str,
        resource_type: str,
        resource_id: str | None,
        detail: dict[str, Any],
    ) -> None:
        """Persist an audit event with sensitive values redacted."""
        self._execute(
            "INSERT INTO audit_events(id, project_id, actor, action, resource_type, resource_id, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                project_id,
                actor,
                action,
                resource_type,
                resource_id,
                json.dumps(redact_mapping(detail)),
                self._ts(utc_now()),
            ),
        )
        self._conn.commit()

    def audit_events(self, project_id: str, limit: int) -> list[dict[str, Any]]:
        """List recent audit events for a project."""
        rows = self._execute(
            "SELECT id, actor, action, resource_type, resource_id, detail, created_at "
            "FROM audit_events WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
            (project_id, limit),
        ).fetchall()
        return [
            {
                "id": str(r[0]),
                "actor": r[1],
                "action": r[2],
                "resource_type": r[3],
                "resource_id": r[4],
                "detail": redact_mapping(decode_json(r[5])),
                "created_at": format_timestamp(r[6]),
            }
            for r in rows
        ]

    def record_replay_state(
        self,
        project_id: str,
        execution_id: str,
        action_id: str,
        *,
        side_effect: bool,
        state: str,
        commit: bool = True,
    ) -> None:
        """Persist durable side-effect replay state for an action."""
        if state not in _REPLAY_STATES:
            raise ValueError(f"invalid replay state: {state}")
        if not self._valid_uuid(execution_id):
            return
        self._execute(
            "INSERT INTO execution_replay_state(execution_id, project_id, action_id, side_effect, state, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(execution_id, action_id) DO UPDATE SET "
            "side_effect=excluded.side_effect, state=excluded.state, updated_at=excluded.updated_at",
            (execution_id, project_id, action_id, self._bool(side_effect), state, self._ts(utc_now())),
        )
        if commit:
            self._conn.commit()

    def get_replay_state(self, project_id: str, execution_id: str) -> dict[str, dict[str, Any]]:
        """Load persisted replay states keyed by action_id."""
        if not self._valid_uuid(execution_id):
            return {}
        rows = self._execute(
            "SELECT action_id, side_effect, state, updated_at FROM execution_replay_state "
            "WHERE project_id=? AND execution_id=?",
            (project_id, execution_id),
        ).fetchall()
        return {
            str(r[0]): {
                "action_id": str(r[0]),
                "side_effect": bool(r[1]),
                "state": str(r[2]),
                "updated_at": format_timestamp(r[3]),
            }
            for r in rows
        }

    def can_dispatch_replay(self, project_id: str, execution_id: str, action_id: str, *, side_effect: bool) -> bool:
        """Return True iff the action is safe to dispatch during replay."""
        if not side_effect:
            return True
        if not self._valid_uuid(execution_id):
            return False
        row = self._execute(
            "SELECT state FROM execution_replay_state WHERE project_id=? AND execution_id=? AND action_id=?",
            (project_id, execution_id, action_id),
        ).fetchone()
        if row is None:
            return True
        return str(row[0]) not in _BLOCKING_REPLAY_STATES

    def verify_replay_action(self, project_id: str, execution_id: str, action_id: str, *, applied: bool) -> None:
        """Resolve an unresolved side-effect replay entry after external verification."""
        if not self._valid_uuid(execution_id):
            return
        new_state = "verified_applied" if applied else "verified_not_applied"
        self.record_replay_state(
            project_id,
            execution_id,
            action_id,
            side_effect=True,
            state=new_state,
            commit=True,
        )
