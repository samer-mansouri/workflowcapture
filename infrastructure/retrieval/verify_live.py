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


def main():
    env_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("knowledge.env")
    load_env(env_path)
    required = ["OPENAI_API_KEY", "WC_NEO4J_PASSWORD", "WC_QDRANT_KEY"]
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        raise SystemExit(f"missing required private environment values: {','.join(missing)}")
    embeddings = OpenAIEmbeddings(os.environ["OPENAI_API_KEY"], dimensions=256)
    vectors = QdrantCapabilities(os.environ.get("WC_QDRANT_URL", "http://127.0.0.1:17333"), os.environ["WC_QDRANT_KEY"], embeddings)
    graph = Neo4jKnowledge(
        os.environ.get("WC_NEO4J_URL", "http://127.0.0.1:17474"),
        os.environ.get("WC_NEO4J_USER", "neo4j"), os.environ["WC_NEO4J_PASSWORD"],
    )
    vectors.initialize()
    result = CapabilityRetrieval(graph, vectors).application_evidence(
        os.environ.get("WC_PROJECT", "demo"), os.environ.get("WC_APPLICATION", "crm.example.test"),
        os.environ.get("WC_RETRIEVAL_QUERY", "save contact"), limit=5,
    )
    print(json.dumps({
        "status": "ok", "project": result["project"], "application": result["application"],
        "vector_count": len(result["vector_baseline"]), "graph_count": len(result["evidence"]),
        "vector_keys": [row["payload"]["key"] for row in result["vector_baseline"]],
        "graph_keys": [row["key"] for row in result["evidence"]],
        "retrieval_trace": result["retrieval_trace"],
        "provenance_count": sum(bool(row.get("provenance")) for row in result["evidence"]),
        "embedding_batches": len(embeddings.usage_records),
    }, sort_keys=True))


if __name__ == "__main__":
    main()
