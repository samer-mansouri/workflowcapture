"""Durable execution job claiming and browser worker runtime.

This module deliberately contains no HTTP or FastAPI dependencies.  A job is
claimed once, and a worker crash after claiming it is recorded as ``uncertain``
so a browser side effect is never dispatched a second time.
"""
from __future__ import annotations

import asyncio
import inspect
import socket
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlsplit

from workflowcapture.executor import ExecutionResult, execute
from workflowcapture.schema import Workflow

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

    def recover_running(self, worker_id: str) -> int:
        # A worker may be executing for at most 300 seconds. Only claims older
        # than that bound can belong to a process that stopped; their outcome
        # is unknown and they must never return to the queue.
        if self.store._postgres:
            cur = self.store._execute(
                "UPDATE executions SET status='uncertain', error=?, finished_at=? "
                "WHERE status='running' AND claimed_at < NOW() - INTERVAL '310 seconds'",
                ("worker stopped after dispatch; outcome is unknown", _now()),
            )
        else:
            cur = self.store._execute(
                "UPDATE executions SET status='uncertain', error=?, finished_at=? "
                "WHERE status='running' AND claimed_at < datetime('now', '-310 seconds')",
                ("worker stopped after dispatch; outcome is unknown", _now()),
            )
        self.store._conn.commit()
        return cur.rowcount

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
        conn.commit()
        if changed != 1:
            return None
        import json
        inputs = row[4] if isinstance(row[4], dict) else json.loads(row[4])
        return {"id": row[0], "project_id": row[1], "workflow_id": row[2], "workflow_version": row[3], "inputs": inputs, "timeout_seconds": row[5], "approved": bool(row[6])}

    def workflow(self, project_id: str, workflow_id: str, version: int) -> Mapping[str, Any] | None:
        return self.store.get_workflow(project_id, workflow_id, version)

    def finish(self, execution_id: str, status: str, outputs: dict[str, Any] | None = None, error: str | None = None) -> None:
        if status not in _TERMINAL:
            raise ValueError(f"invalid terminal status: {status}")
        import json
        self.store._execute(
            "UPDATE executions SET status=?, outputs=?, error=?, finished_at=? WHERE id=? AND status='running'",
            (status, json.dumps(outputs or {}), error, _now(), execution_id),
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
    ) -> None:
        self.repository = repository
        self.browser_factory = browser_factory
        self.worker_id = worker_id or f"{socket.gethostname()}:{uuid.uuid4()}"
        self.approved = approved
        self.allowed_origins = allowed_origins

    def recover(self) -> int:
        return self.repository.recover_running(self.worker_id)

    async def run_once(self) -> ExecutionResult | None:
        job = self.repository.claim_next(self.worker_id)
        if job is None:
            return None
        execution_id = str(job["id"])
        browser = None
        context = None
        try:
            item = self.repository.workflow(str(job["project_id"]), str(job["workflow_id"]), int(job["workflow_version"]))
            if item is None:
                raise RuntimeError("workflow version not found")
            workflow = Workflow.model_validate(item["definition"])
            browser = await self.browser_factory()
            context = await browser.new_context()
            page = await context.new_page()
            origins = self.allowed_origins or _origins(workflow)
            result = await asyncio.wait_for(
                execute(workflow, dict(job["inputs"]), page, allowed_origins=origins, approved=bool(job.get("approved")) or self.approved),
                timeout=max(1, int(job["timeout_seconds"])),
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
