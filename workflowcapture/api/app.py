"""FastAPI application and typed public interface."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from workflowcapture.compiler import compile_recording
from workflowcapture.schema import Workflow

from .auth import api_key_actor
from .models import (
    AuditEventListResponse,
    CapabilityProvenance,
    CapabilitySearchItem,
    CapabilitySearchResponse,
    CompileDecision,
    CompileRequest,
    CompileResponse,
    ExecutionCreate,
    ExecutionEventListResponse,
    ExecutionListResponse,
    ExecutionResponse,
    HealthResponse,
    KnowledgeIngestionStatus,
    RawRecordingCreate,
    RawRecordingListResponse,
    RawRecordingResponse,
    ReadyResponse,
    VectorBaselineItem,
    WorkflowCreate,
    WorkflowListResponse,
    WorkflowSaveResponse,
    WorkflowVersionResponse,
)
from .redaction import (
    MAX_RAW_REQUEST_BYTES,
    MAX_REQUEST_BODY_BYTES,
    RecordingTooLargeError,
    redact_raw_recording,
    sanitize_validation_errors,
)
from .services import (
    KnowledgeService,
    ServiceUnconfiguredError,
    build_neo4j_knowledge_from_env,
    build_recovery_hook_from_env,
    resolve_compiler_provider,
    safe_service_error,
)
from .store import Store


def _configured_store() -> Store:
    url = os.getenv("WORKFLOWCAPTURE_DATABASE_URL")
    if url and not url.startswith("sqlite:///"):
        from .postgres import PostgresStore

        return PostgresStore(url)  # type: ignore[return-value]
    return Store(url)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _map_search_item(project_id: str, item: dict[str, Any]) -> CapabilitySearchItem:
    return CapabilitySearchItem(
        key=str(item["key"]),
        action=str(item.get("action", "")),
        description=str(item.get("description", "")),
        origin=str(item.get("origin", "")),
        project=str(item.get("project") or project_id),
        depth=int(item.get("depth", 0)),
        score=float(item.get("score", item.get("vector_score", 0.0))),
        vector_score=float(item.get("vector_score", 0.0)),
        provenance=CapabilityProvenance(
            seed_keys=[str(v) for v in item.get("seed_keys") or []],
            prerequisites=[str(v) for v in item.get("prerequisites") or []],
            references=[str(v) for v in item.get("references") or []],
            selectors=[dict(v) for v in item.get("selectors") or [] if isinstance(v, dict)],
        ),
    )


def create_app(
    store: Store | None = None,
    *,
    compiler_provider: Any | None = None,
    knowledge_service: Any | None = None,
    recovery_hook: Any | None = None,
) -> FastAPI:
    db = store or _configured_store()
    fixed_knowledge = (
        knowledge_service
        if isinstance(knowledge_service, KnowledgeService)
        else (KnowledgeService(knowledge_service) if knowledge_service is not None else None)
    )
    cached_knowledge: tuple[tuple[str, ...], KnowledgeService | None, str | None] | None = None

    def get_knowledge_service() -> tuple[KnowledgeService | None, str | None]:
        nonlocal cached_knowledge
        if fixed_knowledge is not None:
            return fixed_knowledge, None
        signature = (
            os.getenv("WORKFLOWCAPTURE_NEO4J_URL", ""),
            os.getenv("WORKFLOWCAPTURE_NEO4J_USER", ""),
            os.getenv("WC_NEO4J_PASSWORD", ""),
            os.getenv("WORKFLOWCAPTURE_QDRANT_URL", ""),
            os.getenv("WC_QDRANT_KEY", ""),
            os.getenv("OPENAI_API_KEY", ""),
            os.getenv("WORKFLOWCAPTURE_EMBEDDING_MODEL", ""),
            os.getenv("WORKFLOWCAPTURE_EMBEDDING_DIMENSIONS", ""),
        )
        if cached_knowledge is None or cached_knowledge[0] != signature:
            svc, err = KnowledgeService.from_env()
            cached_knowledge = (signature, svc, err)
        return cached_knowledge[1], cached_knowledge[2]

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

            worker_recovery_hook = recovery_hook if recovery_hook is not None else build_recovery_hook_from_env()
            worker_knowledge = build_neo4j_knowledge_from_env()
            if worker_knowledge is None and fixed_knowledge is not None:
                worker_knowledge = getattr(getattr(fixed_knowledge, "_retrieval", None), "graph", None)
            worker = JobWorker(
                StoreJobRepository(db),
                browser_factory,
                recovery_hook=worker_recovery_hook,
                knowledge=worker_knowledge,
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

    api = FastAPI(
        title="WorkflowCapture API",
        version="1.0.0",
        description="Project scoped workflow recording, compilation, knowledge search, and execution API.",
        lifespan=lifespan,
    )

    @api.middleware("http")
    async def enforce_request_body_limit(request: Request, call_next):
        if request.method == "POST" and request.url.path == "/v1/recordings/raw":
            limit = MAX_RAW_REQUEST_BYTES
            code = "recording_too_large"
            message = "raw recording exceeds maximum size limit"
        else:
            limit = MAX_REQUEST_BODY_BYTES
            code = "payload_too_large"
            message = "request body exceeds maximum size limit"

        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"detail": {"code": "invalid_content_length", "message": "invalid Content-Length header"}},
                )
            if declared < 0:
                return JSONResponse(
                    status_code=400,
                    content={"detail": {"code": "invalid_content_length", "message": "invalid Content-Length header"}},
                )
            if declared > limit:
                return JSONResponse(status_code=413, content={"detail": {"code": code, "message": message}})

        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                return JSONResponse(status_code=413, content={"detail": {"code": code, "message": message}})
            chunks.append(chunk)
        request._body = b"".join(chunks)
        return await call_next(request)

    def project(
        x_project_id: str | None = Header(None, alias="X-Project-ID"),
        authorization: str | None = Header(None),
    ) -> tuple[str, str]:
        if (
            not x_project_id
            or not x_project_id.strip()
            or not authorization
            or not authorization.startswith("Bearer ")
        ):
            raise HTTPException(
                status_code=401,
                detail={"code": "unauthorized", "message": "Bearer authentication required"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        token = authorization[7:]
        if not token or not token.strip():
            raise HTTPException(
                status_code=401,
                detail={"code": "unauthorized", "message": "Bearer authentication required"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not db.project(x_project_id, token):
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "project access denied"})
        return x_project_id, api_key_actor(token)

    @api.exception_handler(RequestValidationError)
    async def request_validation_error(_: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "code": "validation_error",
                "message": "request validation failed",
                "errors": sanitize_validation_errors(exc.errors()),
            },
        )

    async def save_workflow_version(
        project_id: str,
        actor: str,
        payload: WorkflowCreate,
    ) -> WorkflowSaveResponse:
        workflow = payload.workflow
        item = db.create_workflow(project_id, workflow.id, workflow.model_dump(mode="json"))
        db.audit(project_id, actor, "recording.created", "workflow", workflow.id, {"version": item["version"]})

        svc, misconfig_error = get_knowledge_service()
        if misconfig_error:
            knowledge = KnowledgeIngestionStatus(status="failed", error=misconfig_error)
            db.audit(
                project_id,
                actor,
                "knowledge.ingestion_failed",
                "workflow",
                workflow.id,
                {"version": item["version"], "error": misconfig_error},
            )
        elif svc is None:
            knowledge = KnowledgeIngestionStatus(status="skipped")
        else:
            try:
                revision = await svc.learn(project_id, workflow, payload.explanations)
                knowledge = KnowledgeIngestionStatus(status="indexed", revision=revision)
                db.audit(
                    project_id,
                    actor,
                    "knowledge.indexed",
                    "workflow",
                    workflow.id,
                    {"version": item["version"], "revision": revision},
                )
            except Exception as exc:
                err = safe_service_error(exc)
                knowledge = KnowledgeIngestionStatus(status="failed", error=err)
                db.audit(
                    project_id,
                    actor,
                    "knowledge.ingestion_failed",
                    "workflow",
                    workflow.id,
                    {"version": item["version"], "error": err},
                )
        return WorkflowSaveResponse(**item, knowledge=knowledge)

    @api.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @api.get("/ready", response_model=ReadyResponse, tags=["system"])
    async def ready() -> ReadyResponse:
        return ReadyResponse(status="ready")

    @api.post(
        "/v1/recordings/raw",
        status_code=status.HTTP_201_CREATED,
        response_model=RawRecordingResponse,
        tags=["recordings"],
    )
    async def create_raw_recording(payload: RawRecordingCreate, identity=Depends(project)) -> RawRecordingResponse:
        project_id, actor = identity
        try:
            redacted, size_bytes = redact_raw_recording(payload.recording)
        except RecordingTooLargeError as exc:
            raise HTTPException(
                status_code=413,
                detail={"code": "recording_too_large", "message": str(exc)},
            ) from exc
        item = db.create_raw_recording(
            project_id,
            payload.recording.id,
            payload.recording.version,
            payload.name,
            len(redacted["events"]),
            size_bytes,
            redacted,
        )
        db.audit(
            project_id,
            actor,
            "raw_recording.created",
            "raw_recording",
            item["id"],
            {"recording_id": payload.recording.id, "event_count": item["event_count"], "size_bytes": size_bytes},
        )
        return RawRecordingResponse(**item)

    @api.get("/v1/recordings/raw", response_model=RawRecordingListResponse, tags=["recordings"])
    async def list_raw_recordings(
        identity=Depends(project),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> RawRecordingListResponse:
        items = db.list_raw_recordings(identity[0], limit=limit, offset=offset)
        return RawRecordingListResponse(items=[RawRecordingResponse(**item) for item in items])

    @api.get("/v1/recordings/raw/{recording_id}", response_model=RawRecordingResponse, tags=["recordings"])
    async def get_raw_recording(recording_id: str, identity=Depends(project)) -> RawRecordingResponse:
        item = db.get_raw_recording(identity[0], recording_id)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "raw recording not found"})
        return RawRecordingResponse(**item)

    @api.post("/v1/recordings/{recording_id}/compile", response_model=CompileResponse, tags=["recordings"])
    async def compile_raw_recording(
        recording_id: str,
        payload: CompileRequest = Body(default_factory=CompileRequest),
        identity=Depends(project),
    ) -> CompileResponse:
        project_id, actor = identity
        raw = db.get_raw_recording(project_id, recording_id)
        if raw is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "raw recording not found"})
        try:
            provider, model = resolve_compiler_provider(compiler_provider, model_override=payload.model)
        except ServiceUnconfiguredError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "compiler_unconfigured", "message": str(exc)},
            ) from exc

        retrieval_context: list[dict[str, Any]] | None = None
        if payload.use_retrieval:
            svc, misconfig_error = get_knowledge_service()
            if svc is not None and not misconfig_error:
                query = (payload.retrieval_query or raw.get("name") or f"recording {raw['recording_id']}")[:500]
                try:
                    found = await svc.search(project_id, query, limit=payload.retrieval_limit)
                    retrieval_context = found["evidence"]
                except Exception:
                    retrieval_context = None

        try:
            compilation = await compile_recording(raw["recording"], provider, retrieval=retrieval_context)
            validated = Workflow.model_validate(compilation.workflow)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={"code": "compiler_failed", "message": safe_service_error(exc)},
            ) from exc

        decisions = [
            CompileDecision(
                action_id=item.get("action_id"),
                explanation=str(item["explanation"]),
                evidence=[str(ev) for ev in item.get("evidence") or []],
            )
            for item in compilation.decisions
        ]
        db.audit(
            project_id,
            actor,
            "recording.compiled",
            "raw_recording",
            recording_id,
            {"workflow_id": validated.id, "model": model, "usage": compilation.usage},
        )
        return CompileResponse(
            recording_id=recording_id,
            status="draft",
            definition=validated,
            parameters=validated.parameters,
            decisions=decisions,
            warnings=list(compilation.warnings),
            usage=compilation.usage,
            model=model,
            compiled_at=_now_iso(),
        )

    @api.post(
        "/v1/recordings",
        status_code=status.HTTP_201_CREATED,
        response_model=WorkflowSaveResponse,
        tags=["recordings"],
    )
    async def record(payload: WorkflowCreate, identity=Depends(project)) -> WorkflowSaveResponse:
        project_id, actor = identity
        return await save_workflow_version(project_id, actor, payload)

    @api.post(
        "/v1/workflows/{workflow_id}/versions",
        status_code=status.HTTP_201_CREATED,
        response_model=WorkflowSaveResponse,
        tags=["workflows"],
    )
    async def save_version(workflow_id: str, payload: WorkflowCreate, identity=Depends(project)) -> WorkflowSaveResponse:
        project_id, actor = identity
        if payload.workflow.id != workflow_id:
            raise HTTPException(
                status_code=422,
                detail={"code": "workflow_id_mismatch", "message": "workflow.id must match path workflow_id"},
            )
        return await save_workflow_version(project_id, actor, payload)

    @api.get("/v1/workflows", response_model=WorkflowListResponse, tags=["workflows"])
    async def workflows(identity=Depends(project)) -> WorkflowListResponse:
        items = db.list_workflows(identity[0])
        return WorkflowListResponse(items=[WorkflowVersionResponse(**item) for item in items])

    @api.get("/v1/workflows/{workflow_id}/versions", response_model=WorkflowListResponse, tags=["workflows"])
    async def workflow_versions(workflow_id: str, identity=Depends(project)) -> WorkflowListResponse:
        items = db.list_workflow_versions(identity[0], workflow_id)
        if not items:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "workflow not found"})
        return WorkflowListResponse(items=[WorkflowVersionResponse(**item) for item in items])

    @api.get("/v1/workflows/{workflow_id}/versions/{version}", response_model=WorkflowVersionResponse, tags=["workflows"])
    async def workflow(workflow_id: str, version: int, identity=Depends(project)) -> WorkflowVersionResponse:
        item = db.get_workflow(identity[0], workflow_id, version)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "workflow version not found"})
        return WorkflowVersionResponse(**item)

    @api.get("/v1/capabilities/search", response_model=CapabilitySearchResponse, tags=["knowledge"])
    async def search_capabilities(
        q: str = Query(..., min_length=1, max_length=4000),
        limit: int = Query(default=5, ge=1, le=10),
        origin: str | None = Query(default=None, min_length=1, max_length=512),
        identity=Depends(project),
    ) -> CapabilitySearchResponse:
        project_id, _ = identity
        if not q.strip():
            raise HTTPException(status_code=422, detail={"code": "invalid_query", "message": "q must not be blank"})
        svc, misconfig_error = get_knowledge_service()
        if misconfig_error or svc is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "retrieval_unconfigured", "message": misconfig_error or "capability retrieval service is not configured"},
            )
        try:
            result = await svc.search(project_id, q, limit=limit, origin=origin)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={"code": "retrieval_failed", "message": safe_service_error(exc)},
            ) from exc

        items = [_map_search_item(project_id, item) for item in result["evidence"]]
        baseline = [
            VectorBaselineItem(
                id=point["id"],
                score=float(point["score"]),
                payload=dict(point.get("payload") or {}),
            )
            for point in result["vector_baseline"]
        ]
        return CapabilitySearchResponse(query=q, limit=limit, origin=origin, items=items, vector_baseline=baseline)

    @api.post(
        "/v1/workflows/{workflow_id}/versions/{version}/executions",
        status_code=202,
        response_model=ExecutionResponse,
        tags=["executions"],
    )
    async def execute(workflow_id: str, version: int, payload: ExecutionCreate, identity=Depends(project)) -> ExecutionResponse:
        project_id, actor = identity
        item = db.get_workflow(project_id, workflow_id, version)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "workflow version not found"})
        try:
            definition = Workflow.model_validate(item["definition"])
            definition.bind_inputs(payload.inputs)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail={"code": "input_invalid", "message": str(exc)}) from exc
        if (definition.risk == "write" or definition.review_required) and not payload.approved:
            raise HTTPException(status_code=409, detail={"code": "approval_required", "message": "write workflow requires approval"})
        approved_by = actor if payload.approved else None
        job = db.execution(
            project_id,
            workflow_id,
            version,
            payload.inputs,
            payload.timeout_seconds,
            payload.approved,
            approved_by=approved_by,
        )
        db.audit(
            project_id,
            actor,
            "execution.queued",
            "execution",
            job["id"],
            {
                "workflow_version": version,
                "approved": bool(payload.approved),
                "approved_by": job["approved_by"],
                "approved_at": job["approved_at"],
            },
        )
        return ExecutionResponse(**{k: v for k, v in job.items() if k != "project_id"})

    @api.get("/v1/executions", response_model=ExecutionListResponse, tags=["executions"])
    async def list_executions(
        identity=Depends(project),
        workflow_id: str | None = Query(default=None, min_length=1, max_length=128),
        workflow_version: int | None = Query(default=None, ge=1),
        status_filter: Literal["queued", "running", "succeeded", "failed", "uncertain"] | None = Query(
            default=None, alias="status"
        ),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> ExecutionListResponse:
        items = db.list_executions(
            identity[0],
            workflow_id=workflow_id,
            workflow_version=workflow_version,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
        return ExecutionListResponse(items=[ExecutionResponse(**item) for item in items])

    @api.get("/v1/executions/{execution_id}", response_model=ExecutionResponse, tags=["executions"])
    async def execution(execution_id: str, identity=Depends(project)) -> ExecutionResponse:
        item = db.get_execution(identity[0], execution_id)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "execution not found"})
        return ExecutionResponse(**item)

    @api.get("/v1/executions/{execution_id}/events", response_model=ExecutionEventListResponse, tags=["executions"])
    async def execution_events(execution_id: str, identity=Depends(project)) -> ExecutionEventListResponse:
        item = db.get_execution(identity[0], execution_id)
        if item is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "execution not found"})
        return ExecutionEventListResponse(items=item["events"])

    @api.get("/v1/audit-events", response_model=AuditEventListResponse, tags=["audit"])
    async def audit_events(identity=Depends(project), limit: int = 100) -> AuditEventListResponse:
        if limit < 1 or limit > 500:
            raise HTTPException(status_code=422, detail={"code": "invalid_limit", "message": "limit must be between 1 and 500"})
        return AuditEventListResponse(items=db.audit_events(identity[0], limit))

    return api


app = create_app()
