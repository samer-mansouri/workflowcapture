"""FastAPI application and typed public interface."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from workflowcapture.schema import Workflow

from .store import Store


def _configured_store() -> Store:
    url = os.getenv("WORKFLOWCAPTURE_DATABASE_URL")
    if url and not url.startswith("sqlite:///"):
        from .postgres import PostgresStore

        return PostgresStore(url)  # type: ignore[return-value]
    return Store(url)


class WorkflowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow: dict[str, Any]


class ExecutionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: dict[str, Any] = Field(default_factory=dict)
    approved: bool = False
    timeout_seconds: int = Field(default=300, ge=1, le=300)


def create_app(store: Store | None = None) -> FastAPI:
    db = store or _configured_store()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        playwright = None
        task = None
        stop = None
        if os.getenv("WORKFLOWCAPTURE_WORKER_ENABLED", "").lower() in {"1", "true", "yes"}:
            from playwright.async_api import async_playwright
            from .jobs import JobWorker, StoreJobRepository

            playwright = await async_playwright().start()

            async def browser_factory():
                return await playwright.chromium.launch()

            worker = JobWorker(
                StoreJobRepository(db),
                browser_factory,
                approved=os.getenv("WORKFLOWCAPTURE_EXECUTION_APPROVED", "").lower() in {"1", "true", "yes"},
            )
            stop = asyncio.Event()
            task = asyncio.create_task(worker.consume(stop))
        try:
            yield
        finally:
            if stop is not None:
                stop.set()
            if task is not None:
                await task
            if playwright is not None:
                await playwright.stop()

    api = FastAPI(title="WorkflowCapture API", version="1.0.0", description="Project scoped workflow recording and execution foundation.", lifespan=lifespan)

    def project(x_project_id: str | None = Header(None, alias="X-Project-ID"), authorization: str | None = Header(None)) -> tuple[str, str]:
        if not authorization or not authorization.startswith("Bearer ") or not x_project_id:
            raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "Bearer authentication required"}, headers={"WWW-Authenticate": "Bearer"})
        token = authorization[7:]
        if not db.project(x_project_id, token):
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "project access denied"})
        return x_project_id, "api-key"

    @api.exception_handler(RequestValidationError)
    async def request_validation_error(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"code": "validation_error", "message": "request validation failed", "errors": exc.errors()})

    @api.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @api.get("/ready", tags=["system"])
    async def ready() -> dict[str, str]:
        return {"status": "ready"}

    @api.post("/v1/recordings", status_code=status.HTTP_201_CREATED, tags=["recordings"])
    async def record(payload: WorkflowCreate, identity=Depends(project)):
        project_id, actor = identity
        try:
            workflow = Workflow.model_validate(payload.workflow)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail={"code": "workflow_invalid", "message": "workflow failed schema validation", "errors": exc.errors(include_url=False)}) from exc
        item = db.create_workflow(project_id, workflow.id, workflow.model_dump(mode="json"))
        db.audit(project_id, actor, "recording.created", "workflow", workflow.id, {"version": item["version"]})
        return item

    @api.get("/v1/workflows", tags=["workflows"])
    async def workflows(identity=Depends(project)):
        return {"items": db.list_workflows(identity[0])}

    @api.get("/v1/workflows/{workflow_id}/versions/{version}", tags=["workflows"])
    async def workflow(workflow_id: str, version: int, identity=Depends(project)):
        item = db.get_workflow(identity[0], workflow_id, version)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "workflow version not found"})
        return item

    @api.post("/v1/workflows/{workflow_id}/versions/{version}/executions", status_code=202, tags=["executions"])
    async def execute(workflow_id: str, version: int, payload: ExecutionCreate, identity=Depends(project)):
        project_id, actor = identity
        item = db.get_workflow(project_id, workflow_id, version)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "workflow version not found"})
        try:
            definition = Workflow.model_validate(item["definition"])
            definition.bind_inputs(payload.inputs)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail={"code": "input_invalid", "message": str(exc)}) from exc
        if definition.risk == "write" and not payload.approved:
            raise HTTPException(status_code=409, detail={"code": "approval_required", "message": "write workflow requires approval"})
        job = db.execution(project_id, workflow_id, version, payload.inputs, payload.timeout_seconds, payload.approved)
        db.audit(project_id, actor, "execution.queued", "execution", job["id"], {"workflow_version": version})
        return job

    @api.get("/v1/executions/{execution_id}", tags=["executions"])
    async def execution(execution_id: str, identity=Depends(project)):
        item = db.get_execution(identity[0], execution_id)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "execution not found"})
        return item

    @api.get("/v1/audit-events", tags=["audit"])
    async def audit_events(identity=Depends(project), limit: int = 100):
        if limit < 1 or limit > 500:
            raise HTTPException(status_code=422, detail={"code": "invalid_limit", "message": "limit must be between 1 and 500"})
        return {"items": db.audit_events(identity[0], limit)}

    return api


app = create_app()
