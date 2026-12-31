"""Typed Pydantic request and response models for the WorkflowCapture v1 API."""
from __future__ import annotations

import math
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from workflowcapture.schema import Parameter, Selector, Workflow


class StrictAPIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(StrictAPIModel):
    status: Literal["ok"]


class ReadyResponse(StrictAPIModel):
    status: Literal["ready"]


class RawEvent(StrictAPIModel):
    kind: Literal["navigate", "click", "fill", "select", "observe"]
    url: str = Field(min_length=1, max_length=8192)
    timestamp: float | int
    selectors: list[Selector] | None = Field(default=None, max_length=50)
    value: str | None = Field(default=None, max_length=100_000)
    context: dict[str, str] | None = Field(default=None, max_length=50)

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("event url must be an http or https URL")
        return value

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, value: float | int) -> float | int:
        if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) < 0:
            raise ValueError("timestamp must be a finite non-negative number")
        return value


class RawRecording(StrictAPIModel):
    version: Literal["1"]
    id: str = Field(min_length=1, max_length=128)
    events: list[RawEvent] = Field(min_length=1, max_length=5000)


class RawRecordingCreate(StrictAPIModel):
    recording: RawRecording
    name: str | None = Field(default=None, min_length=1, max_length=256)


class RawRecordingResponse(StrictAPIModel):
    id: str
    recording_id: str
    version: Literal["1"]
    name: str | None = None
    event_count: int
    size_bytes: int
    recording: RawRecording
    created_at: str


class RawRecordingListResponse(StrictAPIModel):
    items: list[RawRecordingResponse]


class CompileRequest(StrictAPIModel):
    model: str | None = Field(default=None, min_length=1, max_length=128)
    use_retrieval: bool = True
    retrieval_query: str | None = Field(default=None, min_length=1, max_length=500)
    retrieval_limit: int = Field(default=5, ge=1, le=10)


class CompileDecision(StrictAPIModel):
    action_id: str | None = None
    explanation: str
    evidence: list[str] = Field(default_factory=list)


class CompileResponse(StrictAPIModel):
    recording_id: str
    status: Literal["draft"] = "draft"
    definition: Workflow
    parameters: dict[str, Parameter]
    decisions: list[CompileDecision]
    warnings: list[str]
    usage: dict[str, Any] | None = None
    model: str
    compiled_at: str


class WorkflowCreate(StrictAPIModel):
    workflow: Workflow
    explanations: dict[str, str] | None = None


class KnowledgeIngestionStatus(StrictAPIModel):
    status: Literal["indexed", "skipped", "failed"]
    revision: str | None = None
    error: str | None = None


class WorkflowVersionResponse(StrictAPIModel):
    id: str
    version: int
    definition: Workflow
    created_at: str


class WorkflowSaveResponse(WorkflowVersionResponse):
    knowledge: KnowledgeIngestionStatus


class WorkflowListResponse(StrictAPIModel):
    items: list[WorkflowVersionResponse]


class ExecutionCreate(StrictAPIModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    approved: bool = False
    timeout_seconds: int = Field(default=300, ge=1, le=300)


class ExecutionEventResponse(StrictAPIModel):
    id: str
    seq: int
    event_type: str
    action_id: str | None = None
    kind: str | None = None
    status: str
    error: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class ExecutionEventListResponse(StrictAPIModel):
    items: list[ExecutionEventResponse]


class ExecutionResponse(StrictAPIModel):
    id: str
    workflow_id: str
    workflow_version: int
    status: Literal["queued", "running", "succeeded", "failed", "uncertain"]
    inputs: dict[str, Any]
    outputs: dict[str, Any]
    error: str | None = None
    timeout_seconds: int
    approved: bool = False
    approved_by: str | None = None
    approved_at: str | None = None
    created_at: str
    finished_at: str | None = None
    events: list[ExecutionEventResponse] = Field(default_factory=list)


class ExecutionListResponse(StrictAPIModel):
    items: list[ExecutionResponse]


class CapabilityProvenance(StrictAPIModel):
    seed_keys: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)
    selectors: list[dict[str, Any]] = Field(default_factory=list)


class CapabilitySearchItem(StrictAPIModel):
    key: str
    action: str
    description: str
    origin: str
    project: str
    depth: int
    score: float
    vector_score: float
    provenance: CapabilityProvenance


class VectorBaselineItem(StrictAPIModel):
    id: str | int
    score: float
    payload: dict[str, Any] = Field(default_factory=dict)


class CapabilitySearchResponse(StrictAPIModel):
    query: str
    limit: int
    origin: str | None = None
    items: list[CapabilitySearchItem]
    vector_baseline: list[VectorBaselineItem] = Field(default_factory=list)


class AuditEventResponse(StrictAPIModel):
    id: str
    actor: str
    action: str
    resource_type: str
    resource_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class AuditEventListResponse(StrictAPIModel):
    items: list[AuditEventResponse]
