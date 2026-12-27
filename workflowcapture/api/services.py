"""Compiler and knowledge/GraphRAG service adapters for the API."""
from __future__ import annotations

import asyncio
import json
import os
import threading
from typing import Any, Mapping

from workflowcapture.compiler import OpenAICompatibleProvider, Provider
from workflowcapture.knowledge.graph import Neo4jKnowledge
from workflowcapture.recovery import OpenAIRepairProvider, RecoveryRuntime
from workflowcapture.retrieval.graphrag import (
    CapabilityRetrieval,
    OpenAIEmbeddings,
    QdrantCapabilities,
)
from workflowcapture.schema import Workflow


class ServiceUnconfiguredError(RuntimeError):
    """Raised when a required external service is not configured."""


class ServiceInvocationError(RuntimeError):
    """Raised when an external service call fails."""


def _safe_error(exc: Exception) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text[:300]


class SchemaGuidedOpenAIProvider(OpenAICompatibleProvider):
    """OpenAI-compatible compiler provider enriched with the authoritative Workflow JSON schema."""

    _SCHEMA_GUIDANCE = (
        "\nAuthoritative Workflow JSON Schema (output must strictly conform; extra properties are forbidden):\n"
        + json.dumps(Workflow.model_json_schema(), separators=(",", ":"))
        + "\nRules: place risk and review_required only on the top-level workflow object, never on actions. "
        "Treat navigation_source ui as resulting state evidence, not an extra navigate action (never emit navigate to a record-specific URL). "
        "Parameterize every demonstrated fill value with ${param} references in the corresponding action's value, "
        "preserve ALL non-CSS selector alternatives (both role and text/label) from the capture event on selections while omitting positional CSS alternatives, "
        "and include a nonempty explanation for every decision."
    )

    async def complete(self, prompt: str) -> Any:
        return await super().complete(prompt + self._SCHEMA_GUIDANCE)


def resolve_compiler_provider(
    override: Any | None = None,
    *,
    model_override: str | None = None,
) -> tuple[Provider, str]:
    """Return a real OpenAI-compatible compiler provider or an explicit test override."""
    if override is not None:
        provider = override(model_override) if callable(override) and not hasattr(override, "complete") else override
        model = model_override or getattr(provider, "model", None) or "configured-provider"
        return provider, str(model)

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise ServiceUnconfiguredError("compiler provider API key is not configured")

    base_url = (
        os.getenv("WORKFLOWCAPTURE_OPENAI_BASE_URL", "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
        or "https://api.openai.com/v1"
    )
    model = model_override or os.getenv("WORKFLOWCAPTURE_COMPILER_MODEL", "").strip() or "gpt-4o"
    timeout_raw = os.getenv("WORKFLOWCAPTURE_COMPILER_TIMEOUT", "60").strip()
    timeout = max(5.0, float(timeout_raw))
    provider = SchemaGuidedOpenAIProvider(
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout=timeout,
    )
    return provider, model


class KnowledgeService:
    """Lazy-initialized wrapper around Neo4jKnowledge + QdrantCapabilities + CapabilityRetrieval."""

    def __init__(self, retrieval: Any | None = None) -> None:
        self._override = retrieval
        self._retrieval: Any | None = retrieval
        self._initialized = False
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> tuple[KnowledgeService | None, str | None]:
        """Build a KnowledgeService from environment variables if configured.

        Returns ``(service, misconfigured_reason)``.
        When knowledge endpoints are not configured at all, returns ``(None, None)``.
        """
        neo4j_url = os.getenv("WORKFLOWCAPTURE_NEO4J_URL", "").strip()
        qdrant_url = os.getenv("WORKFLOWCAPTURE_QDRANT_URL", "").strip()
        neo4j_password = os.getenv("WC_NEO4J_PASSWORD", "").strip()
        qdrant_key = os.getenv("WC_QDRANT_KEY", "").strip()
        if not any((neo4j_url, qdrant_url, neo4j_password, qdrant_key)):
            return None, None

        missing = [
            name
            for name, val in (
                ("WORKFLOWCAPTURE_NEO4J_URL", neo4j_url),
                ("WC_NEO4J_PASSWORD", neo4j_password),
                ("WORKFLOWCAPTURE_QDRANT_URL", qdrant_url),
                ("WC_QDRANT_KEY", qdrant_key),
                ("OPENAI_API_KEY", os.getenv("OPENAI_API_KEY", "").strip()),
            )
            if not val
        ]
        if missing:
            return None, f"knowledge service configuration missing: {', '.join(missing)}"

        neo4j_user = os.getenv("WORKFLOWCAPTURE_NEO4J_USER", "neo4j").strip() or "neo4j"
        embedding_model = os.getenv("WORKFLOWCAPTURE_EMBEDDING_MODEL", "text-embedding-3-small").strip()
        dimensions = int(os.getenv("WORKFLOWCAPTURE_EMBEDDING_DIMENSIONS", "256").strip())

        graph = Neo4jKnowledge(neo4j_url, neo4j_user, neo4j_password)
        embeddings = OpenAIEmbeddings(
            os.environ["OPENAI_API_KEY"].strip(),
            model=embedding_model,
            dimensions=dimensions,
        )
        vectors = QdrantCapabilities(qdrant_url, qdrant_key, embeddings)
        return cls(CapabilityRetrieval(graph, vectors)), None

    def _ensure_initialized(self) -> Any:
        if self._retrieval is None:
            raise ServiceUnconfiguredError("knowledge service is not configured")
        if self._initialized:
            return self._retrieval
        with self._lock:
            if not self._initialized:
                graph = getattr(self._retrieval, "graph", None)
                vectors = getattr(self._retrieval, "vectors", None)
                if graph is not None and hasattr(graph, "initialize"):
                    graph.initialize()
                if vectors is not None and hasattr(vectors, "initialize"):
                    vectors.initialize()
                self._initialized = True
        return self._retrieval

    def learn_sync(
        self,
        project_id: str,
        workflow: Workflow,
        explanations: dict[str, str] | None = None,
    ) -> str:
        retrieval = self._ensure_initialized()
        return str(retrieval.learn(project_id, workflow, explanations))

    async def learn(
        self,
        project_id: str,
        workflow: Workflow,
        explanations: dict[str, str] | None = None,
    ) -> str:
        return await asyncio.to_thread(self.learn_sync, project_id, workflow, explanations)

    def search_sync(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 5,
        origin: str | None = None,
    ) -> dict[str, Any]:
        retrieval = self._ensure_initialized()
        raw = retrieval.retrieve(project_id, query, limit=limit, origin=origin)
        if not isinstance(raw, Mapping):
            raise ServiceInvocationError("capability retrieval returned invalid response")
        evidence = raw.get("evidence") or []
        baseline = raw.get("vector_baseline") or []
        for item in evidence:
            if isinstance(item, Mapping) and item.get("project") not in (None, project_id):
                raise ServiceInvocationError("capability retrieval violated project scope")
        return {"evidence": list(evidence), "vector_baseline": list(baseline)}

    async def search(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 5,
        origin: str | None = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self.search_sync, project_id, query, limit=limit, origin=origin)


def safe_service_error(exc: Exception) -> str:
    return _safe_error(exc)


def build_neo4j_knowledge_from_env() -> Neo4jKnowledge | None:
    """Return a configured Neo4jKnowledge client, or None when Neo4j env vars are missing."""
    neo4j_url = os.getenv("WORKFLOWCAPTURE_NEO4J_URL", "").strip()
    neo4j_password = os.getenv("WC_NEO4J_PASSWORD", "").strip()
    if not neo4j_url or not neo4j_password:
        return None
    neo4j_user = os.getenv("WORKFLOWCAPTURE_NEO4J_USER", "neo4j").strip() or "neo4j"
    return Neo4jKnowledge(neo4j_url, neo4j_user, neo4j_password)


class ProjectRecoveryHook:
    """Per-project RecoveryRuntime factory backed by Neo4j, Qdrant, and OpenAI."""

    def __init__(
        self,
        *,
        graph: Neo4jKnowledge,
        vectors: QdrantCapabilities,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout: float = 60.0,
    ) -> None:
        self.graph = graph
        self.vectors = vectors
        self.retrieval = CapabilityRetrieval(graph, vectors)
        self.provider = OpenAIRepairProvider(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout=timeout,
        )
        self._runtimes: dict[str, RecoveryRuntime] = {}
        self._lock = threading.Lock()
        self._initialized = False

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if not self._initialized:
                self.graph.initialize()
                self.vectors.initialize()
                self._initialized = True

    def for_project(self, project_id: str) -> RecoveryRuntime:
        """Return a project-scoped RecoveryRuntime, initializing stores once lazily."""
        with self._lock:
            runtime = self._runtimes.get(project_id)
            if runtime is None:
                runtime = RecoveryRuntime(
                    project=project_id,
                    retrieval=self.retrieval,
                    provider=self.provider,
                    limit=10,
                )
                self._runtimes[project_id] = runtime
        self._ensure_initialized()
        return runtime


def build_recovery_hook_from_env() -> ProjectRecoveryHook | None:
    """Build a per-project RecoveryRuntime hook, or None when Neo4j/Qdrant/key is missing."""
    neo4j_url = os.getenv("WORKFLOWCAPTURE_NEO4J_URL", "").strip()
    neo4j_password = os.getenv("WC_NEO4J_PASSWORD", "").strip()
    qdrant_url = os.getenv("WORKFLOWCAPTURE_QDRANT_URL", "").strip()
    qdrant_key = os.getenv("WC_QDRANT_KEY", "").strip()
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not all((neo4j_url, neo4j_password, qdrant_url, qdrant_key, api_key)):
        return None

    neo4j_user = os.getenv("WORKFLOWCAPTURE_NEO4J_USER", "neo4j").strip() or "neo4j"
    embedding_model = os.getenv("WORKFLOWCAPTURE_EMBEDDING_MODEL", "text-embedding-3-small").strip()
    dimensions = int(os.getenv("WORKFLOWCAPTURE_EMBEDDING_DIMENSIONS", "256").strip())
    base_url = (
        os.getenv("WORKFLOWCAPTURE_OPENAI_BASE_URL", "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
        or "https://api.openai.com/v1"
    )
    repair_model = (
        os.getenv("WORKFLOWCAPTURE_REPAIR_MODEL", "").strip()
        or os.getenv("WORKFLOWCAPTURE_COMPILER_MODEL", "").strip()
        or "gpt-4o-mini"
    )
    timeout_raw = os.getenv("WORKFLOWCAPTURE_REPAIR_TIMEOUT", "60").strip()
    timeout = max(5.0, float(timeout_raw))

    graph = Neo4jKnowledge(neo4j_url, neo4j_user, neo4j_password)
    embeddings = OpenAIEmbeddings(api_key, model=embedding_model, dimensions=dimensions)
    vectors = QdrantCapabilities(qdrant_url, qdrant_key, embeddings)
    return ProjectRecoveryHook(
        graph=graph,
        vectors=vectors,
        api_key=api_key,
        base_url=base_url,
        model=repair_model,
        timeout=timeout,
    )
