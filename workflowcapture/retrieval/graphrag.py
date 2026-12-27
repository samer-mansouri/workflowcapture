"""Fuse semantic matches with persisted capability and prerequisite evidence."""

from math import isfinite
from uuid import NAMESPACE_URL, uuid5

from workflowcapture.knowledge.graph import ServiceHTTPError, request_json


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


class CapabilityRetrieval:
    def __init__(self, graph, vectors: QdrantCapabilities):
        self.graph = graph
        self.vectors = vectors

    def learn(self, project, workflow, explanations=None):
        revision, rows = self.graph.learn(project, workflow, explanations)
        self.vectors.index(project, rows)
        return revision

    def retrieve(self, project, query, *, limit=5, origin=None):
        if not 1 <= limit <= 10:
            raise ValueError("retrieval limit must be between 1 and 10")
        baseline = self.vectors.search(project, query, limit, origin)
        scores = {point["payload"]["key"]: point["score"] for point in baseline}
        evidence = self.graph.evidence(project, list(scores), limit * 2)
        for item in evidence:
            seed_scores = [scores[key] for key in item.get("seed_keys", [item["key"]]) if key in scores]
            if not seed_scores:
                continue
            item["vector_score"] = max(seed_scores)
            item["score"] = item["vector_score"] / (1 + 0.05 * item.get("depth", 0))
            item["score"] += 0.025 * bool(item["references"]) + 0.025 * bool(item["prerequisites"])
        evidence = [item for item in evidence if "score" in item]
        evidence.sort(key=lambda item: (-item["score"], item["key"]))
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
            WITH cap, min(length(path)) AS depth, min(seed_idx) AS seed_rank,
                 collect(DISTINCT seed.key)[..5] AS seed_keys
            ORDER BY CASE WHEN depth = 0 THEN 0 ELSE 1 END, seed_rank, depth, cap.key
            LIMIT $limit
            OPTIONAL MATCH (cap)-[:SUPPORTED_BY]->(ev:Evidence)
            WITH cap, depth, seed_keys, collect(DISTINCT ev.reference)[..5] AS references
            OPTIONAL MATCH (cap)-[:OBSERVED_SELECTOR]->(selector:ObservedSelector)
            RETURN cap.key AS key, cap.action_id AS action, cap.kind AS kind,
                   cap.side_effect AS side_effect, cap.description AS description,
                   cap.origin AS origin, cap.project AS project, depth, seed_keys,
                   references, collect(DISTINCT selector {{.kind, .value, .role}})[..5] AS selectors
            ORDER BY depth, key
            """,
            project=project, application=application, seeds=seeds, limit=limit * 2,
        )
        evidence = []
        for item in rows:
            seed_scores = [scores[key] for key in item.get("seed_keys", []) if key in scores]
            if not seed_scores:
                continue
            item = dict(item)
            item["vector_score"] = max(seed_scores)
            item["score"] = item["vector_score"] / (1 + 0.05 * item.get("depth", 0))
            item["provenance"] = {
                "project": project, "application": application,
                "origin": item.get("origin"), "references": item.get("references", []),
                "selectors": item.get("selectors", []), "depth": item.get("depth", 0),
            }
            evidence.append(item)
        evidence.sort(key=lambda item: (-item["score"], item["key"]))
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
