#!/usr/bin/env python3
"""Comparative evaluation of vector-only vs GraphRAG retrieval on real application corpora."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from benchmarks.espocrm.espocrm_benchmark import workflow as espo_benchmark_workflow  # noqa: E402
from infrastructure.retrieval.verify_live import build_clients  # noqa: E402
from workflowcapture.knowledge.graph import capability_rows  # noqa: E402
from workflowcapture.retrieval.graphrag import CapabilityRetrieval  # noqa: E402
from workflowcapture.schema import Workflow  # noqa: E402

DEFAULT_PROJECT = "graph-real-corpus"
DOLI_APPLICATION = "http://127.0.0.1:18681"
ESPO_APPLICATION = "http://127.0.0.1:18682"
DEFAULT_RECORDED_WORKFLOWS_PATH = Path(__file__).resolve().with_name("recorded_workflows.json")
DEFAULT_QUERY_PLAN_PATH = Path(__file__).resolve().with_name("real_queries.json")


def _explanations_from_decisions(decisions: list[dict] | None) -> dict[str, str]:
    explanations: dict[str, str] = {}
    for decision in decisions or []:
        action_id = decision.get("action_id")
        explanation = decision.get("explanation")
        if isinstance(action_id, str) and action_id and isinstance(explanation, str) and explanation:
            explanations[action_id] = explanation
    return explanations


def load_real_corpus(
    repo_root: Path = _REPO_ROOT,
    recorded_path: Path = DEFAULT_RECORDED_WORKFLOWS_PATH,
) -> list[dict]:
    """Load real-application workflows from benchmarks and live-recorded OpenAI compilations."""
    entries: list[dict] = []

    doli_bench_path = repo_root / "benchmarks" / "dolibarr" / "observed" / "live-workflow.json"
    doli_bench = json.loads(doli_bench_path.read_text(encoding="utf-8"))
    entries.append({
        "label": "dolibarr_benchmark_observed",
        "source": "benchmarks/dolibarr/observed/live-workflow.json",
        "application": DOLI_APPLICATION,
        "workflow": Workflow.model_validate(doli_bench["workflow"]),
        "explanations": _explanations_from_decisions(doli_bench.get("decisions")),
    })

    espo_wf = espo_benchmark_workflow(ESPO_APPLICATION)
    entries.append({
        "label": "espocrm_benchmark_executed",
        "source": "benchmarks/espocrm/espocrm_benchmark.py",
        "application": ESPO_APPLICATION,
        "workflow": espo_wf,
        "explanations": {},
    })

    recorded_items = json.loads(recorded_path.read_text(encoding="utf-8"))
    for item in recorded_items:
        name = item["name"]
        app = DOLI_APPLICATION if name.startswith("doli_") else ESPO_APPLICATION
        entries.append({
            "label": name,
            "source": item.get("source", "recorded_live_and_openai_compiled"),
            "application": app,
            "workflow": Workflow.model_validate(item["workflow"]),
            "explanations": _explanations_from_decisions(item.get("decisions")),
        })

    return entries


def load_query_plan(
    project: str,
    corpus: list[dict],
    query_plan_path: Path = DEFAULT_QUERY_PLAN_PATH,
) -> tuple[str, list[dict]]:
    """Load the frozen query plan file and return its SHA-256 and resolved queries."""
    raw_bytes = query_plan_path.read_bytes()
    plan_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    plan_doc = json.loads(raw_bytes.decode("utf-8"))

    key_by_action: dict[tuple[str, str], str] = {}
    for entry in corpus:
        _, rows = capability_rows(entry["workflow"], project, entry["explanations"])
        for row in rows:
            key_by_action[(entry["workflow"].id, row["action_id"])] = row["key"]

    resolved: list[dict] = []
    use_frozen_keys = plan_doc.get("project") == project
    for spec in plan_doc["queries"]:
        computed_keys = [key_by_action[(wf_id, act_id)] for wf_id, act_id in spec["expected"]]
        if use_frozen_keys and spec.get("expected_keys") != computed_keys:
            raise ValueError(f"frozen expected_keys mismatch for {spec['id']}")
        expected_keys = spec["expected_keys"] if use_frozen_keys else computed_keys
        resolved.append({
            "id": spec["id"],
            "application": spec["application"],
            "query": spec["query"],
            "expected": spec["expected"],
            "expected_keys": expected_keys,
            "expected_actions": [act_id for _, act_id in spec["expected"]],
        })
    return plan_sha256, resolved


def _outcome_label(graph_value: float, vector_value: float) -> str:
    if graph_value > vector_value + 1e-9:
        return "win"
    if graph_value < vector_value - 1e-9:
        return "loss"
    return "tie"


def _rank_summary(expected_keys: list[str], expected_actions: list[str],
                  vector_keys: list[str], graph_keys: list[str]) -> dict:
    vector_index = {key: idx + 1 for idx, key in enumerate(vector_keys)}
    graph_index = {key: idx + 1 for idx, key in enumerate(graph_keys)}
    per_expected = []
    vec_rrs = []
    graph_rrs = []
    for key, action in zip(expected_keys, expected_actions, strict=True):
        v_rank = vector_index.get(key)
        g_rank = graph_index.get(key)
        vec_rrs.append(1.0 / v_rank if v_rank else 0.0)
        graph_rrs.append(1.0 / g_rank if g_rank else 0.0)
        per_expected.append({
            "key": key,
            "action": action,
            "vector_rank": v_rank,
            "graph_rank": g_rank,
        })
    vec_first = min((item["vector_rank"] for item in per_expected if item["vector_rank"] is not None), default=None)
    graph_first = min((item["graph_rank"] for item in per_expected if item["graph_rank"] is not None), default=None)
    vec_mrr = round(sum(vec_rrs) / len(vec_rrs), 4) if vec_rrs else 0.0
    graph_mrr = round(sum(graph_rrs) / len(graph_rrs), 4) if graph_rrs else 0.0
    return {
        "expected_ranks": per_expected,
        "vector_first_hit_rank": vec_first,
        "graph_first_hit_rank": graph_first,
        "vector_mrr": vec_mrr,
        "graph_mrr": graph_mrr,
        "mrr_gain": round(graph_mrr - vec_mrr, 4),
    }


def evaluate(
    retrieval: CapabilityRetrieval,
    graph,
    project: str,
    isolated_project: str,
    corpus: list[dict],
    plan: list[dict],
    *,
    query_plan_sha256: str = "",
    limit: int = 4,
    traversal_depth: int = 2,
) -> dict:
    """Ingest real-application workflows via normal learn() and evaluate vector vs GraphRAG."""
    revisions = []
    total_capabilities = 0
    origin_counts: dict[str, int] = {}
    for entry in corpus:
        workflow = entry["workflow"]
        explanations = entry["explanations"]
        revision = retrieval.learn(project, workflow, explanations)
        _, rows = capability_rows(workflow, project, explanations)
        for row in rows:
            origin_key = row["origin"] or "<empty>"
            origin_counts[origin_key] = origin_counts.get(origin_key, 0) + 1
        total_capabilities += len(rows)
        revisions.append({
            "label": entry["label"],
            "source": entry["source"],
            "application": entry["application"],
            "workflow_id": workflow.id,
            "workflow_name": workflow.name,
            "revision": revision,
            "actions": len(rows),
        })

    edge_count_rows = graph.query(
        "MATCH (:Capability {project:$project})-[r:REQUIRES]->(:Capability {project:$project}) "
        "RETURN count(r) AS requires_edges",
        project=project,
    )
    requires_edge_count = edge_count_rows[0]["requires_edges"] if edge_count_rows else 0

    query_results = []
    for spec in plan:
        expected = spec["expected_keys"]
        application = spec["application"]
        result = retrieval.application_evidence(
            project, application, spec["query"], limit=limit, traversal_depth=traversal_depth,
        )
        vector_keys = [row["payload"]["key"] for row in result["vector_baseline"]]
        graph_keys = [row["key"] for row in result["evidence"]]
        vector_hits = sorted(set(vector_keys) & set(expected))
        graph_hits = sorted(set(graph_keys) & set(expected))

        vector_recall = round(len(vector_hits) / len(expected), 4)
        graph_recall = round(len(graph_hits) / len(expected), 4)
        vector_precision = round(len(vector_hits) / len(vector_keys), 4) if vector_keys else 0.0
        graph_precision = round(len(graph_hits) / len(graph_keys), 4) if graph_keys else 0.0

        ranks = _rank_summary(expected, spec["expected_actions"], vector_keys, graph_keys)
        recall_outcome = _outcome_label(graph_recall, vector_recall)
        precision_outcome = _outcome_label(graph_precision, vector_precision)
        rank_outcome = _outcome_label(ranks["graph_mrr"], ranks["vector_mrr"])

        recovered_prerequisites = [
            {
                "key": row["key"],
                "action": row.get("action"),
                "depth": row.get("depth", 0),
                "seed_keys": row.get("seed_keys", []),
                "provenance": row["provenance"],
            }
            for row in result["evidence"]
            if row["key"] not in vector_keys and row.get("depth", 0) >= 1
        ]
        provenance = [
            {
                "key": row["key"],
                "action": row.get("action"),
                "depth": row.get("depth", 0),
                "vector_score": row.get("vector_score"),
                "score": row.get("score"),
                "provenance": row["provenance"],
            }
            for row in result["evidence"]
        ]
        query_results.append({
            "id": spec["id"],
            "application": application,
            "query": spec["query"],
            "limit": limit,
            "vector_count": len(vector_keys),
            "graph_count": len(graph_keys),
            "expected_keys": expected,
            "expected_actions": spec["expected_actions"],
            "vector_keys": vector_keys,
            "graph_keys": graph_keys,
            "vector_hits": len(vector_hits),
            "graph_hits": len(graph_hits),
            "vector_recall": vector_recall,
            "graph_recall": graph_recall,
            "recall_gain": round(graph_recall - vector_recall, 4),
            "recall_outcome": recall_outcome,
            "vector_precision": vector_precision,
            "graph_precision": graph_precision,
            "precision_gain": round(graph_precision - vector_precision, 4),
            "precision_outcome": precision_outcome,
            "expected_ranks": ranks["expected_ranks"],
            "vector_first_hit_rank": ranks["vector_first_hit_rank"],
            "graph_first_hit_rank": ranks["graph_first_hit_rank"],
            "vector_mrr": ranks["vector_mrr"],
            "graph_mrr": ranks["graph_mrr"],
            "mrr_gain": ranks["mrr_gain"],
            "rank_outcome": rank_outcome,
            "graph_depths": [row.get("depth", 0) for row in result["evidence"]],
            "recovered_prerequisites": recovered_prerequisites,
            "provenance": provenance,
        })

    # Verify isolation against an empty second project AND a second populated project namespace.
    isolated_doli = retrieval.application_evidence(
        isolated_project, DOLI_APPLICATION, plan[0]["query"], limit=limit, traversal_depth=traversal_depth,
    )
    isolated_espo = retrieval.application_evidence(
        isolated_project, ESPO_APPLICATION, plan[-1]["query"], limit=limit, traversal_depth=traversal_depth,
    )
    foreign_seed = plan[0]["expected_keys"][0]
    neo4j_foreign_rows = graph.evidence(isolated_project, [foreign_seed], limit=limit, traversal_depth=traversal_depth)

    populated_second_project = f"{project}-tenant-b"
    retrieval.learn(populated_second_project, corpus[0]["workflow"], corpus[0]["explanations"])
    second_tenant_espo = retrieval.application_evidence(
        populated_second_project, ESPO_APPLICATION, plan[-1]["query"], limit=limit, traversal_depth=traversal_depth,
    )
    second_tenant_foreign_seed = graph.evidence(
        populated_second_project, [foreign_seed], limit=limit, traversal_depth=traversal_depth,
    )

    n = len(query_results)
    mean_vector_recall = round(sum(r["vector_recall"] for r in query_results) / n, 4)
    mean_graph_recall = round(sum(r["graph_recall"] for r in query_results) / n, 4)
    mean_vector_precision = round(sum(r["vector_precision"] for r in query_results) / n, 4)
    mean_graph_precision = round(sum(r["graph_precision"] for r in query_results) / n, 4)
    mean_vector_mrr = round(sum(r["vector_mrr"] for r in query_results) / n, 4)
    mean_graph_mrr = round(sum(r["graph_mrr"] for r in query_results) / n, 4)

    by_application = {}
    for app in sorted({r["application"] for r in query_results}):
        subset = [r for r in query_results if r["application"] == app]
        m = len(subset)
        by_application[app] = {
            "query_count": m,
            "mean_vector_recall": round(sum(r["vector_recall"] for r in subset) / m, 4),
            "mean_graph_recall": round(sum(r["graph_recall"] for r in subset) / m, 4),
            "mean_vector_precision": round(sum(r["vector_precision"] for r in subset) / m, 4),
            "mean_graph_precision": round(sum(r["graph_precision"] for r in subset) / m, 4),
            "mean_vector_mrr": round(sum(r["vector_mrr"] for r in subset) / m, 4),
            "mean_graph_mrr": round(sum(r["graph_mrr"] for r in subset) / m, 4),
            "recall_wins": sum(1 for r in subset if r["recall_outcome"] == "win"),
            "recall_losses": sum(1 for r in subset if r["recall_outcome"] == "loss"),
            "recall_ties": sum(1 for r in subset if r["recall_outcome"] == "tie"),
        }

    return {
        "status": "ok",
        "corpus_kind": "real_applications_only",
        "project": project,
        "isolated_project": isolated_project,
        "populated_second_project": populated_second_project,
        "query_plan_sha256": query_plan_sha256,
        "limit": limit,
        "traversal_depth": traversal_depth,
        "corpus_workflows": revisions,
        "corpus_workflow_count": len(revisions),
        "corpus_capability_count": total_capabilities,
        "capabilities_by_origin": origin_counts,
        "requires_edge_count": requires_edge_count,
        "query_count": n,
        "mean_vector_recall": mean_vector_recall,
        "mean_graph_recall": mean_graph_recall,
        "mean_recall_gain": round(mean_graph_recall - mean_vector_recall, 4),
        "mean_vector_precision": mean_vector_precision,
        "mean_graph_precision": mean_graph_precision,
        "mean_precision_gain": round(mean_graph_precision - mean_vector_precision, 4),
        "mean_vector_mrr": mean_vector_mrr,
        "mean_graph_mrr": mean_graph_mrr,
        "mean_mrr_gain": round(mean_graph_mrr - mean_vector_mrr, 4),
        "recall_wins": sum(1 for r in query_results if r["recall_outcome"] == "win"),
        "recall_losses": sum(1 for r in query_results if r["recall_outcome"] == "loss"),
        "recall_ties": sum(1 for r in query_results if r["recall_outcome"] == "tie"),
        "precision_wins": sum(1 for r in query_results if r["precision_outcome"] == "win"),
        "precision_losses": sum(1 for r in query_results if r["precision_outcome"] == "loss"),
        "precision_ties": sum(1 for r in query_results if r["precision_outcome"] == "tie"),
        "rank_wins": sum(1 for r in query_results if r["rank_outcome"] == "win"),
        "rank_losses": sum(1 for r in query_results if r["rank_outcome"] == "loss"),
        "rank_ties": sum(1 for r in query_results if r["rank_outcome"] == "tie"),
        "max_depth_observed": max((d for r in query_results for d in r["graph_depths"]), default=0),
        "depth_ge_1_absent_from_vector_count": sum(len(r["recovered_prerequisites"]) for r in query_results),
        "by_application": by_application,
        "isolation_check": {
            "isolated_project": isolated_project,
            "doli_vector_count": len(isolated_doli["vector_baseline"]),
            "doli_graph_count": len(isolated_doli["evidence"]),
            "espo_vector_count": len(isolated_espo["vector_baseline"]),
            "espo_graph_count": len(isolated_espo["evidence"]),
            "neo4j_foreign_seed_rows": len(neo4j_foreign_rows),
            "populated_second_project": populated_second_project,
            "populated_second_project_espo_vector_count": len(second_tenant_espo["vector_baseline"]),
            "populated_second_project_espo_graph_count": len(second_tenant_espo["evidence"]),
            "populated_second_project_foreign_seed_rows": len(second_tenant_foreign_seed),
        },
        "queries": query_results,
    }


def main():
    embeddings, vectors, graph = build_clients()
    graph.initialize()
    vectors.initialize()

    project = os.environ.get("WC_PROJECT", DEFAULT_PROJECT)
    isolated_project = os.environ.get("WC_ISOLATED_PROJECT", f"{project}-isolated")
    limit = int(os.environ.get("WC_RETRIEVAL_LIMIT", "4"))
    traversal_depth = int(os.environ.get("WC_TRAVERSAL_DEPTH", "2"))

    corpus = load_real_corpus()
    query_plan_path = Path(os.environ["WC_QUERY_PLAN"]) if os.environ.get("WC_QUERY_PLAN") else DEFAULT_QUERY_PLAN_PATH
    plan_sha256, plan = load_query_plan(project, corpus, query_plan_path)
    retrieval = CapabilityRetrieval(graph, vectors)
    report = evaluate(
        retrieval, graph, project, isolated_project, corpus, plan,
        query_plan_sha256=plan_sha256, limit=limit, traversal_depth=traversal_depth,
    )
    report["embedding_batches"] = len(embeddings.usage_records)
    report["embedding_usage"] = embeddings.usage_records

    failures = []
    if report["query_count"] < 10:
        failures.append("fewer than 10 distinct queries")
    if any(r["vector_count"] > limit or r["graph_count"] > limit for r in report["queries"]):
        failures.append("retrieval result exceeded limit")
    if any(not item.get("provenance") for row in report["queries"] for item in row["provenance"]):
        failures.append("missing provenance on retrieval hit")
    iso = report["isolation_check"]
    if any(
        iso[field] != 0
        for field in (
            "doli_vector_count", "doli_graph_count",
            "espo_vector_count", "espo_graph_count",
            "neo4j_foreign_seed_rows",
            "populated_second_project_espo_vector_count",
            "populated_second_project_espo_graph_count",
            "populated_second_project_foreign_seed_rows",
        )
    ):
        failures.append("project namespace isolation check returned non-zero rows")

    print(json.dumps(report, sort_keys=True))
    if failures:
        raise SystemExit("; ".join(failures))


if __name__ == "__main__":
    main()
