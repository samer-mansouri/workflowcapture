#!/usr/bin/env python3
"""Live GraphRAG comparison; prints observations without credentials or raw payloads."""

import json
import os
import sys
from pathlib import Path

from workflowcapture.knowledge.graph import Neo4jKnowledge
from workflowcapture.retrieval.graphrag import CapabilityRetrieval, OpenAIEmbeddings, QdrantCapabilities


def load_env(path):
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def private_env_paths():
    """Return private env files from CLI arguments or WC_PRIVATE_ENV_DIR."""
    if len(sys.argv) > 1:
        candidates = [Path(argument).expanduser() for argument in sys.argv[1:]]
    elif os.environ.get("WC_PRIVATE_ENV_DIR"):
        candidates = [Path(os.environ["WC_PRIVATE_ENV_DIR"]).expanduser()]
    else:
        return []
    paths = []
    for candidate in candidates:
        if candidate.is_dir():
            paths.extend([candidate / "knowledge.env", candidate / "openai.env"])
        else:
            paths.append(candidate)
    return paths


def load_private_env():
    for path in private_env_paths():
        if path.is_file():
            load_env(path)


def _safe_result(result, embeddings):
    baseline = result["vector_baseline"]
    evidence = result["evidence"]
    baseline_keys = [row["payload"]["key"] for row in baseline]
    graph_keys = [row["key"] for row in evidence]
    return {
        "status": "ok", "project": result["project"], "application": result["application"],
        "query": result["query"], "vector_count": len(baseline), "graph_count": len(evidence),
        "vector_keys": baseline_keys, "graph_keys": graph_keys,
        "recovered_keys": [key for key in graph_keys if key not in baseline_keys],
        "graph_depths": [row.get("depth", 0) for row in evidence],
        "retrieval_trace": result["retrieval_trace"],
        "provenance": [{"key": row["key"], "project": row["provenance"]["project"],
                        "application": row["provenance"]["application"],
                        "references": row["provenance"]["references"],
                        "depth": row["provenance"]["depth"]} for row in evidence],
        "embedding_batches": len(embeddings.usage_records),
        "embedding_usage": embeddings.usage_records,
    }


def build_clients():
    """Load private environment configuration and construct live retrieval clients."""
    load_private_env()
    required = ["OPENAI_API_KEY", "WC_NEO4J_PASSWORD", "WC_QDRANT_KEY"]
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        raise SystemExit(f"missing required private environment values: {','.join(missing)}")
    embeddings = OpenAIEmbeddings(os.environ["OPENAI_API_KEY"], dimensions=256)
    vectors = QdrantCapabilities(
        os.environ.get("WC_QDRANT_URL", "http://127.0.0.1:17333"),
        os.environ["WC_QDRANT_KEY"],
        embeddings,
    )
    graph = Neo4jKnowledge(
        os.environ.get("WC_NEO4J_URL", "http://127.0.0.1:17474"),
        os.environ.get("WC_NEO4J_USER", "neo4j"),
        os.environ["WC_NEO4J_PASSWORD"],
    )
    return embeddings, vectors, graph


def main():
    embeddings, vectors, graph = build_clients()
    vectors.initialize()
    result = CapabilityRetrieval(graph, vectors).application_evidence(
        os.environ.get("WC_PROJECT", "demo"), os.environ.get("WC_APPLICATION", "crm.example.test"),
        os.environ.get("WC_RETRIEVAL_QUERY", "save contact"),
        limit=int(os.environ.get("WC_RETRIEVAL_LIMIT", "5")),
        traversal_depth=int(os.environ.get("WC_TRAVERSAL_DEPTH", "2")),
    )
    print(json.dumps(_safe_result(result, embeddings), sort_keys=True))


if __name__ == "__main__":
    main()
