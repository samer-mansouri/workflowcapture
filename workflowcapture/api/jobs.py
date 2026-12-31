"""Durable execution job claiming and browser worker runtime.

This module deliberately contains no HTTP or FastAPI dependencies. A job is
claimed once, and a crash or mid-execution failure after a side effect may have
been dispatched is persisted as ``uncertain`` with durable replay state so a
browser side effect is never dispatched a second time.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import socket
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import datetime, timezone
from typing import Any, Protocol

from workflowcapture.executor import ExecutionResult, execute
from workflowcapture.origins import (
    extract_url_origin,
    validate_allowed_origins,
    validate_write_guard_exceptions,
)
from workflowcapture.schema import Action, Workflow

from ._persistence import format_timestamp
from .redaction import redact_mapping

_RECOVERY_INTERVAL_SECONDS = 30.0
_TERMINAL = {"succeeded", "failed", "uncertain"}
_TEMPLATE_REF = re.compile(r"\$\{[^}]+\}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _first_origin(origins: set[str]) -> str | None:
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


def _side_effect_may_have_dispatched(workflow: Workflow, events: list[dict[str, Any]]) -> bool:
    side_effect_ids = {action.id for action in workflow.actions if action.side_effect}
    if not side_effect_ids:
        return False
    return any(
        event.get("action_id") in side_effect_ids and event.get("status") in {"started", "succeeded"}
        for event in events
    )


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
            proj_cols = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'projects'"
                ).fetchall()
            }
            if "write_guard_exceptions" not in proj_cols:
                conn.execute(
                    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS write_guard_exceptions JSONB NOT NULL DEFAULT '[]'::jsonb"
                )
            exec_cols = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'executions'"
                ).fetchall()
            }
            if "worker_id" not in exec_cols:
                conn.execute("ALTER TABLE executions ADD COLUMN IF NOT EXISTS worker_id TEXT")
            if "claimed_at" not in exec_cols:
                conn.execute("ALTER TABLE executions ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ")
            if "approved_by" not in exec_cols:
                conn.execute("ALTER TABLE executions ADD COLUMN IF NOT EXISTS approved_by TEXT")
            if "approved_at" not in exec_cols:
                conn.execute("ALTER TABLE executions ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ")
        else:
            project_cols = {row[1] for row in conn.execute("PRAGMA table_info(projects)")}
            if "write_guard_exceptions" not in project_cols:
                conn.execute("ALTER TABLE projects ADD COLUMN write_guard_exceptions TEXT NOT NULL DEFAULT '[]'")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(executions)")}
            if "worker_id" not in columns:
                conn.execute("ALTER TABLE executions ADD COLUMN worker_id TEXT")
            if "claimed_at" not in columns:
                conn.execute("ALTER TABLE executions ADD COLUMN claimed_at TEXT")
            if "approved_by" not in columns:
                conn.execute("ALTER TABLE executions ADD COLUMN approved_by TEXT")
            if "approved_at" not in columns:
                conn.execute("ALTER TABLE executions ADD COLUMN approved_at TEXT")
        conn.commit()

    def project_origins(self, project_id: str) -> tuple[set[str], bool]:
        """Return operator-configured (allowed_origins, allow_private_origins) for a project."""
        return self.store.get_project_origins(project_id)

    def project_write_guard_exceptions(self, project_id: str) -> set[str]:
        """Return operator-configured narrow write-guard exceptions for a project."""
        getter = getattr(self.store, "get_project_write_guard_exceptions", None)
        if getter is None:
            return set()
        return set(getter(project_id))

    def record_replay_state(
        self,
        project_id: str,
        execution_id: str,
        action_id: str,
        *,
        side_effect: bool,
        state: str,
    ) -> None:
        record = getattr(self.store, "record_replay_state", None)
        if record is not None:
            record(project_id, execution_id, action_id, side_effect=side_effect, state=state)

    def can_dispatch_replay(self, project_id: str, execution_id: str, action_id: str, *, side_effect: bool) -> bool:
        check = getattr(self.store, "can_dispatch_replay", None)
        if check is None:
            return True
        return bool(check(project_id, execution_id, action_id, side_effect=side_effect))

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
                "RETURNING id, project_id, workflow_id, workflow_version",
                (reason, _now()),
            ).fetchall()
            count = len(rows)
        else:
            rows = self.store._execute(
                "SELECT id, project_id, workflow_id, workflow_version FROM executions "
                "WHERE status='running' AND claimed_at IS NOT NULL "
                "AND julianday(claimed_at) < julianday('now', '-310 seconds')"
            ).fetchall()
            count = 0
            if rows:
                ids = [r[0] for r in rows]
                placeholders = ", ".join("?" for _ in ids)
                count = self.store._execute(
                    f"UPDATE executions SET status='uncertain', error=?, finished_at=? "
                    f"WHERE status='running' AND id IN ({placeholders})",
                    (reason, _now(), *ids),
                ).rowcount
        for exec_id, project_id, workflow_id, workflow_version in rows:
            self._redact_stored_inputs(str(exec_id))
            self._record_event(
                str(project_id),
                str(exec_id),
                "recovery",
                "uncertain",
                error=reason,
                detail={"worker_id": worker_id, "reason": reason},
            )
            item = self.workflow(str(project_id), str(workflow_id), int(workflow_version))
            if item is not None:
                defn = item.get("definition") or {}
                actions = defn.get("actions") if isinstance(defn, Mapping) else None
                if isinstance(actions, list):
                    existing = self.store.get_replay_state(str(project_id), str(exec_id))
                    for action in actions:
                        if (
                            isinstance(action, Mapping)
                            and action.get("side_effect")
                            and isinstance(action.get("id"), str)
                            and existing.get(action["id"], {}).get("state") != "completed"
                        ):
                            self.store.record_replay_state(
                                str(project_id),
                                str(exec_id),
                                action["id"],
                                side_effect=True,
                                state="unresolved",
                                commit=False,
                            )
        self.store._conn.commit()
        return count

    def claim_next(self, worker_id: str) -> Mapping[str, Any] | None:
        conn = self.store._conn
        if self.store._postgres:
            row = conn.execute(
                "SELECT id, project_id, workflow_id, workflow_version, inputs, "
                "timeout_seconds, approved, approved_by, approved_at "
                "FROM executions WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1"
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id, project_id, workflow_id, workflow_version, inputs, "
                "timeout_seconds, approved, approved_by, approved_at "
                "FROM executions WHERE status='queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
        if row is None:
            conn.commit()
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
            "approved_by": row[7],
            "approved_at": format_timestamp(row[8]),
        }

    def workflow(self, project_id: str, workflow_id: str, version: int) -> Mapping[str, Any] | None:
        return self.store.get_workflow(project_id, workflow_id, version)

    def _redact_stored_inputs(self, execution_id: str) -> None:
        """Drop secrets that a finished run no longer needs; the caller commits."""
        row = self.store._execute("SELECT inputs FROM executions WHERE id=?", (execution_id,)).fetchone()
        inputs = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        self.store._execute(
            "UPDATE executions SET inputs=? WHERE id=?", (json.dumps(redact_mapping(inputs)), execution_id)
        )

    def finish(self, execution_id: str, status: str, outputs: dict[str, Any] | None = None, error: str | None = None) -> None:
        if status not in _TERMINAL:
            raise ValueError(f"invalid terminal status: {status}")
        safe_outputs = redact_mapping(outputs or {})
        if self.store._postgres:
            row = self.store._execute(
                "UPDATE executions SET status=?, outputs=?, error=?, finished_at=? "
                "WHERE id=? AND status='running' RETURNING project_id",
                (status, json.dumps(safe_outputs), error, _now(), execution_id),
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
                (status, json.dumps(safe_outputs), error, _now(), execution_id),
            )
        if project_id is not None:
            self._redact_stored_inputs(str(execution_id))
            self._record_event(
                project_id,
                str(execution_id),
                "execution",
                status,
                error=error,
                detail={"output_keys": sorted(safe_outputs.keys())},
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
        allowed_origins: set[str] | None = None,
        allow_private_origins: bool = False,
        write_guard_exceptions: Iterable[str] | None = None,
        recovery_hook: Any | None = None,
        knowledge: Any | None = None,
    ) -> None:
        self.repository = repository
        self.browser_factory = browser_factory
        self.worker_id = worker_id or f"{socket.gethostname()}:{uuid.uuid4()}"
        self.allowed_origins = allowed_origins
        self.allow_private_origins = allow_private_origins
        self.write_guard_exceptions = set(write_guard_exceptions) if write_guard_exceptions is not None else None
        self.recovery_hook = recovery_hook
        self.knowledge = knowledge if knowledge is not None else getattr(recovery_hook, "graph", None)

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

    def _resolve_project_origin_settings(self, project_id: str, workflow: Workflow) -> tuple[set[str], bool]:
        if self.allowed_origins is not None:
            raw_origins = self.allowed_origins
            allow_private = self.allow_private_origins
        else:
            loader = getattr(self.repository, "project_origins", None)
            if loader is None:
                raise RuntimeError("project allowed_origins configuration is required")
            raw_origins, allow_private = loader(project_id)
        origins = validate_allowed_origins(raw_origins, allow_private_origins=allow_private)
        for action in workflow.actions:
            if action.kind == "navigate" and isinstance(action.url, str) and not _TEMPLATE_REF.search(action.url):
                action_origin = extract_url_origin(action.url)
                if action_origin not in origins:
                    raise RuntimeError(f"navigation origin {action_origin!r} is not in project allowed_origins")
        return origins, allow_private

    def _resolve_project_origins(self, project_id: str, workflow: Workflow) -> set[str]:
        origins, _ = self._resolve_project_origin_settings(project_id, workflow)
        return origins

    def _resolve_write_guard_exceptions(self, project_id: str, origins: set[str]) -> set[str]:
        if self.write_guard_exceptions is not None:
            raw = self.write_guard_exceptions
        else:
            loader = getattr(self.repository, "project_write_guard_exceptions", None)
            raw = loader(project_id) if loader is not None else set()
        return validate_write_guard_exceptions(raw, allowed_origins=origins)

    async def _resolve_recovery_hook(self, project_id: str) -> tuple[Any | None, Any | None]:
        """Resolve (in_flight_recovery_runtime, post_failure_hook) for a project."""
        hook = self.recovery_hook
        if hook is None:
            return None, None
        if hasattr(hook, "for_project"):
            runtime = await asyncio.to_thread(hook.for_project, project_id)
            return runtime, None
        if hasattr(hook, "propose"):
            return hook, None
        if callable(hook):
            params = inspect.signature(hook).parameters
            if "execution_id" in params or len(params) > 1:
                return None, hook
            runtime = hook(project_id)
            if inspect.isawaitable(runtime):
                runtime = await runtime
            if runtime is None:
                return None, None
            if hasattr(runtime, "propose"):
                return runtime, None
            return None, runtime
        raise TypeError("recovery_hook must expose .for_project(...), .propose(...), or be callable")

    async def _record_knowledge_outcome(
        self,
        project_id: str,
        execution_id: str,
        *,
        status: str,
        workflow_id: str,
        action_id: str = "",
        detail: str = "",
        evidence: list[str] | None = None,
    ) -> None:
        if self.knowledge is None:
            return
        try:
            await asyncio.to_thread(
                self.knowledge.record_outcome,
                project_id,
                execution_id,
                status=status,
                workflow_id=workflow_id,
                action_id=action_id,
                detail=(detail or "")[:2000],
                evidence=evidence or [],
            )
        except Exception as exc:
            self._emit_event(
                project_id,
                execution_id,
                "knowledge",
                "failed",
                action_id=action_id or None,
                error=str(exc)[:300],
                detail={"operation": "record_outcome"},
            )

    def _persist_replay_from_events(
        self,
        project_id: str,
        execution_id: str,
        workflow: Workflow,
        events: list[dict[str, Any]],
    ) -> None:
        recorder = getattr(self.repository, "record_replay_state", None)
        if recorder is None:
            return
        by_action: dict[str, set[str]] = {}
        for event in events:
            aid = event.get("action_id")
            if isinstance(aid, str):
                by_action.setdefault(aid, set()).add(str(event.get("status", "")))
        for action in workflow.actions:
            if not action.side_effect:
                continue
            statuses = by_action.get(action.id, set())
            if "succeeded" in statuses:
                recorder(project_id, execution_id, action.id, side_effect=True, state="completed")
            elif "started" in statuses:
                recorder(project_id, execution_id, action.id, side_effect=True, state="unresolved")

    def _mark_unfinished_side_effects_unresolved(
        self,
        project_id: str,
        execution_id: str,
        workflow: Workflow,
        completed_ids: set[str],
    ) -> None:
        recorder = getattr(self.repository, "record_replay_state", None)
        if recorder is None:
            return
        for action in workflow.actions:
            if action.side_effect and action.id not in completed_ids:
                recorder(project_id, execution_id, action.id, side_effect=True, state="unresolved")

    async def _run_recovery_hook(
        self,
        hook: Any,
        project_id: str,
        execution_id: str,
        workflow: Workflow,
        result: ExecutionResult,
        origin: str | None,
    ) -> None:
        if hook is None:
            return
        failed = _failed_action(workflow, result.events)
        try:
            action_id, detail = await _invoke_recovery_hook(
                hook,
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
        workflow: Workflow | None = None
        entered_execute = False
        succeeded_actions: set[str] = set()
        workflow_id = str(job["workflow_id"])
        try:
            item = self.repository.workflow(project_id, workflow_id, int(job["workflow_version"]))
            if item is None:
                raise RuntimeError("workflow version not found")
            workflow = Workflow.model_validate(item["definition"])
            origins, allow_private = self._resolve_project_origin_settings(project_id, workflow)
            write_exceptions = self._resolve_write_guard_exceptions(project_id, origins)
            runtime_hook, post_hook = await self._resolve_recovery_hook(project_id)

            is_approved = bool(job.get("approved"))
            if workflow.risk == "write" or workflow.review_required:
                if not is_approved or not job.get("approved_by") or not job.get("approved_at"):
                    raise RuntimeError("write workflow requires per-execution approval with approver and timestamp")

            can_dispatch = getattr(self.repository, "can_dispatch_replay", None)
            if can_dispatch is not None:
                for action in workflow.actions:
                    if action.side_effect and not can_dispatch(project_id, execution_id, action.id, side_effect=True):
                        raise RuntimeError(f"replay blocked for side-effect action {action.id!r}")

            browser = await self.browser_factory()
            context = await browser.new_context()
            page = await context.new_page()

            def on_event(event: dict[str, Any]) -> None:
                aid = event.get("action_id")
                ev_status = str(event.get("status", "succeeded"))
                ev_type = str(event.get("event_type", "action"))
                if ev_type == "recovery":
                    detail: dict[str, Any] = {}
                    if "evidence_refs" in event:
                        detail["evidence_refs"] = list(event.get("evidence_refs") or [])
                    if isinstance(event.get("graph_evidence"), list):
                        detail["evidence_count"] = len(event["graph_evidence"])
                    if event.get("rationale"):
                        detail["rationale"] = event["rationale"]
                    if event.get("selectors"):
                        detail["selectors"] = event["selectors"]
                    persisted_status = "failed" if ev_status == "repair_failed" else ev_status
                    self._emit_event(
                        project_id,
                        execution_id,
                        "recovery",
                        persisted_status,
                        action_id=aid,
                        kind=event.get("kind"),
                        error=event.get("error"),
                        detail=detail,
                    )
                    return
                if isinstance(aid, str) and ev_status == "succeeded":
                    succeeded_actions.add(aid)
                    for act in workflow.actions:
                        if act.id == aid and act.side_effect:
                            recorder = getattr(self.repository, "record_replay_state", None)
                            if recorder is not None:
                                recorder(project_id, execution_id, aid, side_effect=True, state="completed")
                            break
                self._emit_event(
                    project_id,
                    execution_id,
                    "action",
                    ev_status,
                    action_id=aid,
                    kind=event.get("kind"),
                )

            entered_execute = True
            result = await asyncio.wait_for(
                execute(
                    workflow,
                    dict(job["inputs"]),
                    page,
                    allowed_origins=origins,
                    approved=is_approved,
                    allow_private_origins=allow_private,
                    write_guard_exceptions=write_exceptions,
                    on_event=on_event,
                    recovery_runtime=runtime_hook,
                ),
                timeout=max(1, int(job["timeout_seconds"])),
            )
            self._persist_replay_from_events(project_id, execution_id, workflow, result.events)
            final_status = result.status
            failed = _failed_action(workflow, result.events) if result.status == "failed" else None
            if result.status == "failed":
                self._emit_event(
                    project_id,
                    execution_id,
                    "action",
                    "failed",
                    action_id=failed.id if failed else None,
                    kind=failed.kind if failed else None,
                    error=result.error,
                )
                if _side_effect_may_have_dispatched(workflow, result.events):
                    final_status = "uncertain"
                    self._emit_event(
                        project_id,
                        execution_id,
                        "recovery",
                        "uncertain",
                        action_id=failed.id if failed else None,
                        kind=failed.kind if failed else None,
                        error=result.error,
                        detail={"reason": "failure after side-effect dispatch"},
                    )
                if post_hook is not None:
                    await self._run_recovery_hook(
                        post_hook,
                        project_id,
                        execution_id,
                        workflow,
                        result,
                        _first_origin(origins),
                    )
            self.repository.finish(execution_id, final_status, result.outputs, result.error)
            outcome_evidence = [
                str(ref)
                for ev in result.events
                if ev.get("status") == "repaired"
                for ref in (ev.get("evidence_refs") or [])
            ] or [
                str(ev["action_id"])
                for ev in result.events
                if ev.get("status") == "succeeded" and isinstance(ev.get("action_id"), str)
            ]
            await self._record_knowledge_outcome(
                project_id,
                execution_id,
                status=final_status,
                workflow_id=workflow.id,
                action_id=failed.id if failed is not None else "",
                detail=result.error or "",
                evidence=outcome_evidence[:20],
            )
            if final_status != result.status:
                return ExecutionResult(final_status, result.outputs, result.events, result.error)
            return result
        except asyncio.TimeoutError:
            if workflow is not None:
                self._mark_unfinished_side_effects_unresolved(project_id, execution_id, workflow, succeeded_actions)
            reason = "execution timed out; dispatch outcome is unknown"
            self.repository.finish(execution_id, "uncertain", {}, reason)
            await self._record_knowledge_outcome(
                project_id,
                execution_id,
                status="uncertain",
                workflow_id=workflow.id if workflow is not None else workflow_id,
                detail=reason,
            )
            return ExecutionResult("uncertain", {}, [], reason)
        except Exception as exc:
            if entered_execute and workflow is not None and any(a.side_effect for a in workflow.actions):
                self._mark_unfinished_side_effects_unresolved(project_id, execution_id, workflow, succeeded_actions)
                self.repository.finish(execution_id, "uncertain", {}, str(exc))
                await self._record_knowledge_outcome(
                    project_id,
                    execution_id,
                    status="uncertain",
                    workflow_id=workflow.id,
                    detail=str(exc),
                )
                return ExecutionResult("uncertain", {}, [], str(exc))
            self.repository.finish(execution_id, "failed", {}, str(exc))
            await self._record_knowledge_outcome(
                project_id,
                execution_id,
                status="failed",
                workflow_id=workflow.id if workflow is not None else workflow_id,
                detail=str(exc),
            )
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
        next_recovery = time.monotonic() + _RECOVERY_INTERVAL_SECONDS
        while not stop.is_set():
            if time.monotonic() >= next_recovery:
                # A claim is only provably abandoned after its time limit, which may pass after startup.
                self.recover()
                next_recovery = time.monotonic() + _RECOVERY_INTERVAL_SECONDS
            result = await self.run_once()
            if result is None:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=0.25)
                except asyncio.TimeoutError:
                    pass
