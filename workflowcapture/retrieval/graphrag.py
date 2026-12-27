"""Fuse semantic matches with persisted capability and prerequisite evidence."""

import re
from math import isfinite
from uuid import NAMESPACE_URL, uuid5

from workflowcapture.knowledge.graph import ServiceHTTPError, request_json

_EDGE_TYPE_PRIORITY = {"": 0, "self": 0, "seed": 0, "requires": 1}
_NUMERIC_VERSION_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$", re.IGNORECASE)


def _edge_type_rank(edge_type: str | None) -> tuple[int, str]:
    normalized = (edge_type or "").strip().lower()
    return (_EDGE_TYPE_PRIORITY.get(normalized, 2), normalized)


def _parsed_version(version: object) -> tuple[int, tuple[int, ...], str]:
    if isinstance(version, int) and not isinstance(version, bool):
        return (1, (version,), str(version))
    raw = "" if version is None else str(version).strip()
    match = _NUMERIC_VERSION_RE.match(raw)
    if match:
        return (1, tuple(int(part) for part in match.group(1).split(".")), raw)
    return (0, (), raw)


def _version_sort_key(item: dict) -> tuple:
    return (
        _parsed_version(item.get("workflow_version")),
        int(item.get("learned_order") or 0),
        str(item.get("learned_at") or ""),
        str(item.get("key") or ""),
    )


def _collapse_workflow_versions(items: list[dict], *, project: str) -> list[dict]:
    """Collapse multiple versions of the same workflow action within (project, origin)."""
    best_by_identity: dict[tuple, dict] = {}
    for item in items:
        item_project = item.get("project") if item.get("project") is not None else project
        item_origin = item.get("origin") or ""
        workflow_id = item.get("workflow_id") or ""
        action_id = item.get("action") or item.get("action_id") or ""
        if workflow_id and action_id:
            identity: tuple = ("wf_action", item_project, item_origin, workflow_id, action_id)
        else:
            identity = ("key", item_project, item_origin, item["key"])
        current = best_by_identity.get(identity)
        if current is None:
            best_by_identity[identity] = item
            continue
        candidate_rank = (
            _version_sort_key(item),
            item["score"],
            item["own_vector_score"],
            -item.get("depth", 0),
        )
        current_rank = (
            _version_sort_key(current),
            current["score"],
            current["own_vector_score"],
            -current.get("depth", 0),
        )
        if candidate_rank > current_rank:
            best_by_identity[identity] = item
    return list(best_by_identity.values())


def _rank_sort_key(item: dict) -> tuple:
    return (
        -item["score"],
        -item["own_vector_score"],
        item.get("depth", 0),
        _edge_type_rank(item.get("edge_type")),
        item["key"],
    )


def _score_evidence_item(
    item: dict,
    scores: dict[str, float],
    own_scores: dict[str, float],
    *,
    bonus_for_evidence: bool = False,
) -> dict | None:
    seed_hits = [hit for hit in (item.get("seed_hits") or []) if hit.get("seed_key") in scores]
    if seed_hits:
        best_hit = max(
            seed_hits,
            key=lambda hit: (
                scores[hit["seed_key"]] / (1 + 0.05 * hit.get("depth", 0)),
                -hit.get("depth", 0),
                -_edge_type_rank(hit.get("edge_type"))[0],
            ),
        )
        vector_score = scores[best_hit["seed_key"]]
        score = vector_score / (1 + 0.05 * best_hit.get("depth", 0))
    else:
        seed_keys = item.get("seed_keys")
        if seed_keys is None:
            seed_keys = [item["key"]]
        seed_scores = [scores[key] for key in seed_keys if key in scores]
        if not seed_scores:
            return None
        vector_score = max(seed_scores)
        score = vector_score / (1 + 0.05 * item.get("depth", 0))
    if bonus_for_evidence:
        score += 0.025 * bool(item.get("references")) + 0.025 * bool(item.get("prerequisites"))
    scored = dict(item)
    scored["vector_score"] = vector_score
    scored["own_vector_score"] = (
        float(item["own_vector_score"])
        if item.get("own_vector_score") is not None
        else float(own_scores.get(item["key"], 0.0))
    )
    scored["score"] = score
    return scored


class OpenAIEmbeddings:
    def __init__(self, api_key: str, model: str = "text-embedding-3-small", dimensions: int = 256):
        if not api_key:
            raise ValueError("an OpenAI API key is required for embeddings")
        if not 16 <= dimensions <= 1536:
            raise ValueError("embedding dimensions must be between 16 and 1536")
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model
        self.dimensions = dimensions
        self.usage_records = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not 1 <= len(texts) <= 24 or any(not text.strip() or len(text) > 4000 for text in texts):
            raise ValueError("embedding input exceeds the allowed batch or text size")
        response = request_json(
            "https://api.openai.com/v1/embeddings", method="POST", headers=self.headers,
            payload={"input": texts, "model": self.model, "dimensions": self.dimensions, "encoding_format": "float"},
        )
        if isinstance(response.get("usage"), dict):
            self.usage_records.append(response["usage"])
        data = sorted(response["data"], key=lambda item: item["index"])
        vectors = [item["embedding"] for item in data]
        if [item["index"] for item in data] != list(range(len(texts))) or any(
            len(vector) != self.dimensions or not all(isinstance(x, (int, float)) and isfinite(x) for x in vector)
            for vector in vectors
        ):
            raise ValueError("embedding provider returned an unexpected vector shape")
        return vectors


class QdrantCapabilities:
    def __init__(self, base_url: str, api_key: str, embeddings: OpenAIEmbeddings):
        self.url = base_url.rstrip("/") + "/collections/workflowcapture_capabilities"
        self.headers = {"api-key": api_key}
        self.embeddings = embeddings
        self._last_query_vectors: dict[tuple[str, str], list[float]] = {}

    def _remember_query_vector(self, query: str, vector: list[float]) -> None:
        key = (self.embeddings.model, query)
        self._last_query_vectors[key] = vector
        if len(self._last_query_vectors) > 16:
            oldest = next(iter(self._last_query_vectors))
            del self._last_query_vectors[oldest]

    def initialize(self):
        try:
            metadata = request_json(self.url, headers=self.headers)
        except ServiceHTTPError as error:
            if error.status != 404:
                raise
            request_json(self.url, method="PUT", headers=self.headers,
                         payload={"vectors": {"size": self.embeddings.dimensions, "distance": "Cosine"}})
            return
        expected = metadata["result"]["config"]["params"]["vectors"]["size"]
        if expected != self.embeddings.dimensions:
            raise ValueError("the configured embedding size differs from the existing collection")

    def index(self, project: str, rows: list[dict]):
        model = self.embeddings.model
        for offset in range(0, len(rows), 24):
            batch = rows[offset:offset + 24]
            # Stable IDs allow complete retries without duplicate evidence points.
            ids = [str(uuid5(NAMESPACE_URL, f'{model}:{row["key"]}')) for row in batch]
            existing = request_json(self.url + "/points", method="POST", headers=self.headers,
                                    payload={"ids": ids, "with_payload": False, "with_vector": False})
            present = {item["id"] for item in existing["result"]}
            fresh = [(point_id, row) for point_id, row in zip(ids, batch, strict=True) if point_id not in present]
            if not fresh:
                continue
            vectors = self.embeddings.embed([row["description"] for _, row in fresh])
            points = [
                {"id": point_id, "vector": vector, "payload": {
                    "key": row["key"], "project": project, "model": model,
                    "origin": row["origin"], "description": row["description"],
                }}
                for (point_id, row), vector in zip(fresh, vectors, strict=True)
            ]
            request_json(self.url + "/points?wait=true", method="PUT", headers=self.headers,
                         payload={"points": points})

    def search(self, project: str, query: str, limit: int = 8, origin: str | None = None):
        if not 1 <= limit <= 20:
            raise ValueError("search limit must be between 1 and 20")
        vector, = self.embeddings.embed([query])
        self._remember_query_vector(query, vector)
        scope = [
            {"key": "project", "match": {"value": project}},
            {"key": "model", "match": {"value": self.embeddings.model}},
        ]
        if origin:
            scope.append({"key": "origin", "match": {"value": origin}})
        response = request_json(
            self.url + "/points/query", method="POST", headers=self.headers,
            payload={"query": vector, "filter": {"must": scope}, "limit": limit, "with_payload": True},
        )
        return response["result"]["points"]

    def scores_for_keys(self, project: str, query: str, keys: list[str], origin: str | None = None) -> dict[str, float]:
        """Return own vector similarity scores for candidate keys without re-embedding cached queries."""
        unique_keys = list(dict.fromkeys(key for key in keys if key))
        if not unique_keys:
            return {}
        vector = self._last_query_vectors.get((self.embeddings.model, query))
        if vector is None:
            vector, = self.embeddings.embed([query])
            self._remember_query_vector(query, vector)
        found: dict[str, float] = {}
        for offset in range(0, len(unique_keys), 64):
            chunk = unique_keys[offset:offset + 64]
            scope = [
                {"key": "project", "match": {"value": project}},
                {"key": "model", "match": {"value": self.embeddings.model}},
                {"key": "key", "match": {"any": chunk}},
            ]
            if origin:
                scope.append({"key": "origin", "match": {"value": origin}})
            response = request_json(
                self.url + "/points/query", method="POST", headers=self.headers,
                payload={"query": vector, "filter": {"must": scope}, "limit": len(chunk), "with_payload": True},
            )
            for point in response["result"]["points"]:
                payload = point.get("payload") or {}
                if payload.get("key"):
                    found[payload["key"]] = point["score"]
        return found


class CapabilityRetrieval:
    def __init__(self, graph, vectors: QdrantCapabilities):
        self.graph = graph
        self.vectors = vectors

    def learn(self, project, workflow, explanations=None, *, workflow_version=None):
        if workflow_version is None:
            revision, rows = self.graph.learn(project, workflow, explanations)
        else:
            revision, rows = self.graph.learn(
                project, workflow, explanations, workflow_version=workflow_version,
            )
        self.vectors.index(project, rows)
        return revision

    def _own_scores(self, project: str, query: str, rows: list[dict],
                    baseline_scores: dict[str, float], origin: str | None) -> dict[str, float]:
        own_scores = dict(baseline_scores)
        missing = [
            row["key"] for row in rows
            if row.get("key") and row["key"] not in own_scores and row.get("own_vector_score") is None
        ]
        if missing and hasattr(self.vectors, "scores_for_keys"):
            own_scores.update(self.vectors.scores_for_keys(project, query, missing, origin))
        return own_scores

    def _rank_candidates(
        self,
        project: str,
        query: str,
        rows: list[dict],
        baseline_scores: dict[str, float],
        *,
        origin: str | None,
        bonus_for_evidence: bool = False,
    ) -> list[dict]:
        own_scores = self._own_scores(project, query, rows, baseline_scores, origin)
        scored = []
        for item in rows:
            candidate = _score_evidence_item(
                item, baseline_scores, own_scores, bonus_for_evidence=bonus_for_evidence,
            )
            if candidate is not None:
                scored.append(candidate)
        collapsed = _collapse_workflow_versions(scored, project=project)
        collapsed.sort(key=_rank_sort_key)
        return collapsed

    def action_history(self, project, workflow_id, action_id, *, origin, limit=10):
        """Return stored versions of one workflow action, including those a later version replaced."""
        return self.graph.action_history(project, workflow_id, action_id, origin, limit)

    def retrieve(self, project, query, *, limit=5, origin=None):
        if not 1 <= limit <= 10:
            raise ValueError("retrieval limit must be between 1 and 10")
        baseline = self.vectors.search(project, query, limit, origin)
        scores = {point["payload"]["key"]: point["score"] for point in baseline}
        rows = self.graph.evidence(project, list(scores), limit * 2)
        evidence = self._rank_candidates(
            project, query, rows, scores, origin=origin, bonus_for_evidence=True,
        )
        return {"vector_baseline": baseline[:limit], "evidence": evidence[:limit]}

    def application_evidence(self, project, application, query, *, limit=5, traversal_depth=2):
        """Return provenance preserving evidence for compiler and repair inputs.

        ``application`` is matched against the persisted Application.origin field. The
        graph query is deliberately bounded and repeats the project predicate on every
        tenant owned node so a shared database cannot cross project boundaries.
        """
        if not project or not application:
            raise ValueError("project and application are required")
        if not 1 <= limit <= 10:
            raise ValueError("retrieval limit must be between 1 and 10")
        if not 0 <= traversal_depth <= 3:
            raise ValueError("graph traversal depth must be between 0 and 3")
        baseline = self.vectors.search(project, query, limit, application)
        scores = {point["payload"]["key"]: point["score"] for point in baseline}
        seeds = list(scores)
        rows = self.graph.query(
            f"""
            UNWIND CASE WHEN size($seeds) = 0 THEN [] ELSE range(0, size($seeds) - 1) END AS seed_idx
            WITH $seeds[seed_idx] AS seed_key, seed_idx
            MATCH (app:Application {{project:$project, origin:$application}})-[:EXPOSES]->
                  (seed:Capability {{key:seed_key, project:$project}})
            MATCH path=(seed)-[:REQUIRES*0..{traversal_depth}]->(cap:Capability {{project:$project}})
            WITH cap, seed, seed_idx, min(length(path)) AS path_depth,
                 collect(CASE WHEN length(path) = 0 THEN '' ELSE type(last(relationships(path))) END) AS path_edges
            WITH cap,
                 min(path_depth) AS depth,
                 min(seed_idx) AS seed_rank,
                 collect(DISTINCT {{seed_key: seed.key, depth: path_depth, edge_type: head(path_edges)}}) AS seed_hits,
                 collect(DISTINCT seed.key)[..5] AS seed_keys
            OPTIONAL MATCH (cap_rev:WorkflowRevision {{project:$project}})-[:CONTAINS]->(cap)
            OPTIONAL MATCH (all_rev:WorkflowRevision)-[:CONTAINS]->(latest_cand:Capability)
            WHERE cap_rev IS NOT NULL
              AND all_rev.project = $project
              AND all_rev.workflow_id = cap_rev.workflow_id
              AND latest_cand.project = $project
              AND latest_cand.action_id = cap.action_id
              AND latest_cand.origin = cap.origin
            WITH cap, cap_rev, depth, seed_rank, seed_hits, seed_keys, all_rev, latest_cand
            ORDER BY CASE WHEN all_rev IS NULL THEN 1 ELSE 0 END,
                     size(CASE WHEN all_rev IS NULL OR all_rev.version IS NULL THEN '' ELSE toString(all_rev.version) END) DESC,
                     CASE WHEN all_rev IS NULL OR all_rev.version IS NULL THEN '' ELSE toString(all_rev.version) END DESC,
                     CASE WHEN all_rev IS NULL OR all_rev.learned_order IS NULL THEN 0 ELSE all_rev.learned_order END DESC,
                     CASE WHEN all_rev IS NULL OR all_rev.learned_at IS NULL THEN '' ELSE all_rev.learned_at END DESC,
                     latest_cand.key DESC
            WITH cap, cap_rev, depth, seed_rank, seed_hits, seed_keys,
                 head(collect(CASE WHEN latest_cand IS NULL THEN cap ELSE latest_cand END)) AS target_cap,
                 head(collect(CASE WHEN all_rev IS NULL THEN cap_rev ELSE all_rev END)) AS target_rev
            WITH target_cap AS cap, target_rev,
                 min(depth) AS depth,
                 min(seed_rank) AS seed_rank,
                 reduce(acc = [], item IN collect(seed_hits) | acc + item) AS seed_hits,
                 reduce(acc = [], item IN collect(seed_keys) | acc + item)[..5] AS seed_keys
            ORDER BY CASE WHEN depth = 0 THEN 0 ELSE 1 END, seed_rank, depth, cap.key
            LIMIT $limit
            OPTIONAL MATCH (cap)-[:SUPPORTED_BY]->(ev:Evidence)
            WITH cap, target_rev, depth, seed_rank, seed_hits, seed_keys, collect(DISTINCT ev.reference)[..5] AS references
            OPTIONAL MATCH (cap)-[:OBSERVED_SELECTOR]->(selector:ObservedSelector)
            RETURN cap.key AS key, cap.action_id AS action, cap.kind AS kind,
                   cap.side_effect AS side_effect, cap.description AS description,
                   cap.origin AS origin, cap.project AS project, depth, seed_keys, seed_hits,
                   CASE WHEN depth = 0 THEN '' ELSE head([h IN seed_hits WHERE h.depth = depth | h.edge_type]) END AS edge_type,
                   target_rev.workflow_id AS workflow_id,
                   target_rev.version AS workflow_version,
                   target_rev.learned_order AS learned_order,
                   target_rev.learned_at AS learned_at,
                   references, collect(DISTINCT selector {{.kind, .value, .role}})[..5] AS selectors
            ORDER BY depth, key
            """,
            project=project, application=application, seeds=seeds, limit=limit * 2,
        )
        ranked = self._rank_candidates(
            project, query, rows, scores, origin=application, bonus_for_evidence=False,
        )
        evidence = []
        for item in ranked:
            item["provenance"] = {
                "project": project, "application": application,
                "origin": item.get("origin"), "references": item.get("references", []),
                "selectors": item.get("selectors", []), "depth": item.get("depth", 0),
            }
            evidence.append(item)
        selected = evidence[:limit]
        return {
            "query": query,
            "project": project,
            "application": application,
            "vector_baseline": baseline[:limit],
            "evidence": selected,
            "retrieval_trace": [
                {"key": point["payload"]["key"], "vector_score": point["score"], "graph_score": None}
                for point in baseline[:limit]
            ] + [
                {"key": item["key"], "vector_score": item["vector_score"],
                 "graph_score": item["score"], "depth": item.get("depth", 0)}
                for item in selected
            ],
            "compilation_input": self._input_projection(selected, "compile"),
            "repair_input": self._input_projection(selected, "repair"),
        }

    @staticmethod
    def _input_projection(evidence, purpose):
        return [{
            "key": item["key"], "action": item.get("action"),
            "description": item.get("description", ""), "references": item.get("references", []),
            "selectors": item.get("selectors", []), "provenance": item["provenance"],
            "purpose": purpose,
        } for item in evidence]
