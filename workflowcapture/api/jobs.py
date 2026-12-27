"""Durable execution job claiming and browser worker runtime.

This module deliberately contains no HTTP or FastAPI dependencies.  A job is
claimed once, and a worker crash after claiming it is recorded as ``uncertain``
so a browser side effect is never dispatched a second time.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import socket
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlsplit

from workflowcapture.executor import ExecutionResult, execute
from workflowcapture.schema import Action, Workflow

_TERMINAL = {"succeeded", "failed", "uncertain"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _origins(workflow: Workflow) -> set[str]:
    values: set[str] = set()
    for action in workflow.actions:
        if action.kind != "navigate" or not isinstance(action.url, str):
            continue
        parts = urlsplit(action.url)
        if parts.scheme in {"http", "https"} and parts.hostname:
            host = parts.hostname.lower()
            port = parts.port
            if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
                host += f":{port}"
            values.add(f"{parts.scheme}://{host}")
    return values


def _first_origin(workflow: Workflow, allowed_origins: set[str] | None) -> str | None:
    origins = allowed_origins or _origins(workflow)
    return next(iter(sorted(origins)), None)


def _failed_action(workflow: Workflow, events: list[dict[str, Any]]) -> Action | None:
    action_id: str | None = None
    for event in reversed(events):
        if event.get("status") == "failed" and isinstance(event.get("action_id"), str):
            action_id = event["action_id"]
            break
    if action_id is None:
        for event in reversed(events):
            if event.get("status") == "started" and isinstance(event.get("action_id"), str):
                action_id = event["action_id"]
                break
    if action_id is None:
        return None
    for action in workflow.actions:
        if action.id == action_id:
            return action
    return None


def _serialize_proposal(proposal: Any, evidence: list[dict[str, Any]] | None) -> tuple[str | None, dict[str, Any]]:
    if hasattr(proposal, "model_dump"):
        data = proposal.model_dump(mode="json", exclude_none=True)
    elif isinstance(proposal, Mapping):
        data = dict(proposal)
    else:
        data = {"proposal": str(proposal)}
    action_id = data.get("action_id") if isinstance(data.get("action_id"), str) else None
    detail: dict[str, Any] = dict(data)
    if evidence is not None:
        detail["evidence_count"] = len(evidence)
    return action_id, detail


async def _invoke_recovery_hook(
    hook: Any,
    *,
    project_id: str,
    execution_id: str,
    workflow: Workflow,
    action: Action | None,
    result: ExecutionResult,
    origin: str | None,
) -> tuple[str | None, dict[str, Any]]:
    """Invoke either a RecoveryRuntime-compatible object or a callable recovery hook."""
    if hasattr(hook, "propose") and action is not None:
        outcome = hook.propose(workflow, action, result.error or "workflow execution failed", origin=origin)
        if inspect.isawaitable(outcome):
            outcome = await outcome
        if isinstance(outcome, tuple) and len(outcome) == 2:
            proposal, evidence = outcome
            return _serialize_proposal(proposal, list(evidence) if isinstance(evidence, list) else None)
        return _serialize_proposal(outcome, None)
    if callable(hook):
        outcome = hook(
            project_id=project_id,
            execution_id=execution_id,
            workflow=workflow,
            action=action,
            result=result,
            origin=origin,
        )
        if inspect.isawaitable(outcome):
            outcome = await outcome
        if outcome is None:
            return action.id if action else None, {"status": "no_proposal"}
        return _serialize_proposal(outcome, None)
    raise TypeError("recovery_hook must expose .propose(...) or be callable")


class JobRepository(Protocol):
    """Persistence contract required by :class:`JobWorker`."""

    def recover_running(self, worker_id: str) -> int: ...
    def claim_next(self, worker_id: str) -> Mapping[str, Any] | None: ...
    def workflow(self, project_id: str, workflow_id: str, version: int) -> Mapping[str, Any] | None: ...
    def finish(self, execution_id: str, status: str, outputs: dict[str, Any] | None = None, error: str | None = None) -> None: ...


class StoreJobRepository:
    """Job repository for the existing Store, including restart-safe claiming."""

    def __init__(self, store: Any):
        self.store = store
        self._ensure_columns()

    def _ensure_columns(self) -> None:
        conn = self.store._conn
        if self.store._postgres:
            conn.execute("ALTER TABLE executions ADD COLUMN IF NOT EXISTS worker_id TEXT")
            conn.execute("ALTER TABLE executions ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ")
        else:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(executions)")}
            if "worker_id" not in columns:
                conn.execute("ALTER TABLE executions ADD COLUMN worker_id TEXT")
            if "claimed_at" not in columns:
                conn.execute("ALTER TABLE executions ADD COLUMN claimed_at TEXT")
        conn.commit()

    def _record_event(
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
    ) -> None:
        insert = getattr(self.store, "_insert_execution_event", None)
        if insert is not None:
            insert(
                project_id,
                execution_id,
                event_type,
                status,
                action_id=action_id,
                kind=kind,
                error=error,
                detail=detail,
            )

    def append_event(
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
    ) -> None:
        """Persist and commit a single execution or recovery event."""
        append = getattr(self.store, "append_execution_event", None)
        if append is not None:
            append(
                project_id,
                execution_id,
                event_type,
                status,
                action_id=action_id,
                kind=kind,
                error=error,
                detail=detail,
            )

    def recover_running(self, worker_id: str) -> int:
        # A worker may be executing for at most 300 seconds. Only claims older
        # than that bound can belong to a process that stopped; their outcome
        # is unknown and they must never return to the queue.
        reason = "worker stopped after dispatch; outcome is unknown"
        if self.store._postgres:
            rows = self.store._execute(
                "UPDATE executions SET status='uncertain', error=?, finished_at=? "
                "WHERE status='running' AND claimed_at < NOW() - INTERVAL '310 seconds' "
                "RETURNING id, project_id",
                (reason, _now()),
            ).fetchall()
            count = len(rows)
        else:
            rows = self.store._execute(
                "SELECT id, project_id FROM executions "
                "WHERE status='running' AND claimed_at < datetime('now', '-310 seconds')"
            ).fetchall()
            count = self.store._execute(
                "UPDATE executions SET status='uncertain', error=?, finished_at=? "
                "WHERE status='running' AND claimed_at < datetime('now', '-310 seconds')",
                (reason, _now()),
            ).rowcount
        for exec_id, project_id in rows:
            self._record_event(
                str(project_id),
                str(exec_id),
                "recovery",
                "uncertain",
                error=reason,
                detail={"worker_id": worker_id, "reason": reason},
            )
        self.store._conn.commit()
        return count

    def claim_next(self, worker_id: str) -> Mapping[str, Any] | None:
        conn = self.store._conn
        if self.store._postgres:
            row = conn.execute(
                "SELECT id, project_id, workflow_id, workflow_version, inputs, timeout_seconds, approved "
                "FROM executions WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1"
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id, project_id, workflow_id, workflow_version, inputs, timeout_seconds, approved "
                "FROM executions WHERE status='queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        changed = self.store._execute(
            "UPDATE executions SET status='running', worker_id=?, claimed_at=? WHERE id=? AND status='queued'",
            (worker_id, _now(), row[0]),
        ).rowcount
        if changed == 1:
            self._record_event(
                str(row[1]),
                str(row[0]),
                "execution",
                "running",
                detail={"worker_id": worker_id},
            )
        conn.commit()
        if changed != 1:
            return None
        inputs = row[4] if isinstance(row[4], dict) else json.loads(row[4])
        return {
            "id": str(row[0]),
            "project_id": row[1],
            "workflow_id": row[2],
            "workflow_version": row[3],
            "inputs": inputs,
            "timeout_seconds": row[5],
            "approved": bool(row[6]),
        }

    def workflow(self, project_id: str, workflow_id: str, version: int) -> Mapping[str, Any] | None:
        return self.store.get_workflow(project_id, workflow_id, version)

    def finish(self, execution_id: str, status: str, outputs: dict[str, Any] | None = None, error: str | None = None) -> None:
        if status not in _TERMINAL:
            raise ValueError(f"invalid terminal status: {status}")
        if self.store._postgres:
            row = self.store._execute(
                "UPDATE executions SET status=?, outputs=?, error=?, finished_at=? "
                "WHERE id=? AND status='running' RETURNING project_id",
                (status, json.dumps(outputs or {}), error, _now(), execution_id),
            ).fetchone()
            project_id = str(row[0]) if row else None
        else:
            row = self.store._execute(
                "SELECT project_id FROM executions WHERE id=? AND status='running'",
                (execution_id,),
            ).fetchone()
            project_id = str(row[0]) if row else None
            self.store._execute(
                "UPDATE executions SET status=?, outputs=?, error=?, finished_at=? WHERE id=? AND status='running'",
                (status, json.dumps(outputs or {}), error, _now(), execution_id),
            )
        if project_id is not None:
            self._record_event(
                project_id,
                str(execution_id),
                "execution",
                status,
                error=error,
                detail={"output_keys": sorted((outputs or {}).keys())},
            )
        self.store._conn.commit()


class JobWorker:
    """Consumes queued executions with one dispatch per claimed job."""

    def __init__(
        self,
        repository: JobRepository,
        browser_factory: Callable[[], Awaitable[Any]],
        *,
        worker_id: str | None = None,
        approved: bool = False,
        allowed_origins: set[str] | None = None,
        recovery_hook: Any | None = None,
    ) -> None:
        self.repository = repository
        self.browser_factory = browser_factory
        self.worker_id = worker_id or f"{socket.gethostname()}:{uuid.uuid4()}"
        self.approved = approved
        self.allowed_origins = allowed_origins
        self.recovery_hook = recovery_hook

    def recover(self) -> int:
        return self.repository.recover_running(self.worker_id)

    def _emit_event(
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
    ) -> None:
        append = getattr(self.repository, "append_event", None)
        if append is not None:
            append(
                project_id,
                execution_id,
                event_type,
                status,
                action_id=action_id,
                kind=kind,
                error=error,
                detail=detail,
            )

    async def _run_recovery_hook(
        self,
        project_id: str,
        execution_id: str,
        workflow: Workflow,
        result: ExecutionResult,
        origin: str | None,
    ) -> None:
        if self.recovery_hook is None:
            return
        failed = _failed_action(workflow, result.events)
        try:
            action_id, detail = await _invoke_recovery_hook(
                self.recovery_hook,
                project_id=project_id,
                execution_id=execution_id,
                workflow=workflow,
                action=failed,
                result=result,
                origin=origin,
            )
            self._emit_event(
                project_id,
                execution_id,
                "recovery",
                "proposed",
                action_id=action_id,
                kind=failed.kind if failed else None,
                detail=detail,
            )
        except Exception as exc:
            self._emit_event(
                project_id,
                execution_id,
                "recovery",
                "failed",
                action_id=failed.id if failed else None,
                kind=failed.kind if failed else None,
                error=str(exc),
                detail={"reason": "recovery hook failed"},
            )

    async def run_once(self) -> ExecutionResult | None:
        job = self.repository.claim_next(self.worker_id)
        if job is None:
            return None
        execution_id = str(job["id"])
        project_id = str(job["project_id"])
        browser = None
        context = None
        try:
            item = self.repository.workflow(project_id, str(job["workflow_id"]), int(job["workflow_version"]))
            if item is None:
                raise RuntimeError("workflow version not found")
            workflow = Workflow.model_validate(item["definition"])
            browser = await self.browser_factory()
            context = await browser.new_context()
            page = await context.new_page()
            origins = self.allowed_origins or _origins(workflow)

            def on_event(event: dict[str, Any]) -> None:
                self._emit_event(
                    project_id,
                    execution_id,
                    "action",
                    str(event.get("status", "succeeded")),
                    action_id=event.get("action_id"),
                    kind=event.get("kind"),
                )

            result = await asyncio.wait_for(
                execute(
                    workflow,
                    dict(job["inputs"]),
                    page,
                    allowed_origins=origins,
                    approved=bool(job.get("approved")) or self.approved,
                    on_event=on_event,
                ),
                timeout=max(1, int(job["timeout_seconds"])),
            )
            if result.status == "failed":
                failed = _failed_action(workflow, result.events)
                self._emit_event(
                    project_id,
                    execution_id,
                    "action",
                    "failed",
                    action_id=failed.id if failed else None,
                    kind=failed.kind if failed else None,
                    error=result.error,
                )
                await self._run_recovery_hook(
                    project_id,
                    execution_id,
                    workflow,
                    result,
                    _first_origin(workflow, origins),
                )
            self.repository.finish(execution_id, result.status, result.outputs, result.error)
            return result
        except asyncio.TimeoutError:
            self.repository.finish(execution_id, "uncertain", {}, "execution timed out; dispatch outcome is unknown")
            return ExecutionResult("failed", {}, [], "execution timed out; dispatch outcome is unknown")
        except Exception as exc:
            self.repository.finish(execution_id, "failed", {}, str(exc))
            return ExecutionResult("failed", {}, [], str(exc))
        finally:
            if context is not None:
                await context.close()
            if browser is not None:
                close = getattr(browser, "close", None)
                if close is not None:
                    value = close()
                    if inspect.isawaitable(value):
                        await value

    async def consume(self, stop: asyncio.Event) -> None:
        self.recover()
        while not stop.is_set():
            result = await self.run_once()
            if result is None:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=0.25)
                except asyncio.TimeoutError:
                    pass
