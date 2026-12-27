#!/usr/bin/env python3
"""Reusable comparative evaluation of vector-only vs GraphRAG capability retrieval."""

import json
import os
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from infrastructure.retrieval.verify_live import build_clients  # noqa: E402
from workflowcapture.knowledge.graph import capability_rows  # noqa: E402
from workflowcapture.retrieval.graphrag import CapabilityRetrieval  # noqa: E402
from workflowcapture.schema import Workflow  # noqa: E402

DEFAULT_APPLICATION = "https://synthetic-ops.example.test"


def synthetic_corpus(application: str = DEFAULT_APPLICATION) -> list[tuple[Workflow, dict[str, str]]]:
    """Build application-agnostic synthetic workflows with persisted prerequisite chains."""
    specs = [
        (
            {
                "version": "1", "id": "wf_refund_credit", "name": "Billing credit workflow",
                "objective": "Issue credit note after compliance check",
                "parameters": {}, "outputs": [], "risk": "write", "review_required": True,
                "evidence": ["trace:billing"],
                "actions": [
                    {"id": "open_billing_workspace", "kind": "navigate", "url": f"{application}/billing", "evidence": ["capture:billing:01"]},
                    {"id": "verify_tax_exemption_badge", "kind": "click", "selectors": [{"kind": "text", "value": "Tax Compliance Seal"}], "evidence": ["capture:billing:02"]},
                    {"id": "post_credit_adjustment", "kind": "click", "selectors": [{"kind": "text", "value": "Issue Credit Note"}], "side_effect": True, "evidence": ["capture:billing:03"]},
                ],
            },
            {
                "open_billing_workspace": "Open ledger workspace billing console",
                "verify_tax_exemption_badge": "Inspect regulatory compliance seal on header",
                "post_credit_adjustment": "Apply customer credit note adjustment and refund balance",
            },
        ),
        (
            {
                "version": "1", "id": "wf_vendor_payout", "name": "Treasury payout workflow",
                "objective": "Release supplier wire transfer after routing check",
                "parameters": {}, "outputs": [], "risk": "write", "review_required": True,
                "evidence": ["trace:treasury"],
                "actions": [
                    {"id": "open_treasury_console", "kind": "navigate", "url": f"{application}/treasury", "evidence": ["capture:treasury:01"]},
                    {"id": "confirm_bank_iban_checksum", "kind": "click", "selectors": [{"kind": "text", "value": "Validate IBAN Checksum"}], "evidence": ["capture:treasury:02"]},
                    {"id": "release_supplier_disbursement", "kind": "click", "selectors": [{"kind": "text", "value": "Authorize Vendor Payout"}], "side_effect": True, "evidence": ["capture:treasury:03"]},
                ],
            },
            {
                "open_treasury_console": "Open treasury settlement console",
                "confirm_bank_iban_checksum": "Verify routing checksum digest for receiving institution",
                "release_supplier_disbursement": "Release approved supplier disbursement wire transfer",
            },
        ),
        (
            {
                "version": "1", "id": "wf_inventory_quarantine", "name": "Warehouse quarantine workflow",
                "objective": "Place defective lot on hold after thermal sensor check",
                "parameters": {}, "outputs": [], "risk": "write", "review_required": True,
                "evidence": ["trace:warehouse"],
                "actions": [
                    {"id": "open_warehouse_terminal", "kind": "navigate", "url": f"{application}/warehouse", "evidence": ["capture:wh:01"]},
                    {"id": "snapshot_temperature_gauge", "kind": "read_text", "selectors": [{"kind": "label", "value": "Cold Chain Sensor"}], "output": "temp", "evidence": ["capture:wh:02"]},
                    {"id": "quarantine_defective_lot", "kind": "click", "selectors": [{"kind": "text", "value": "Place Lot Hold"}], "side_effect": True, "evidence": ["capture:wh:03"]},
                ],
            },
            {
                "open_warehouse_terminal": "Open warehouse terminal screen",
                "snapshot_temperature_gauge": "Record thermal telemetry reading from storage bay",
                "quarantine_defective_lot": "Quarantine defective warehouse inventory batch",
            },
        ),
        (
            {
                "version": "1", "id": "wf_access_revocation", "name": "Identity revocation workflow",
                "objective": "Revoke employee access after sealing hardware keychain",
                "parameters": {}, "outputs": [], "risk": "write", "review_required": True,
                "evidence": ["trace:identity"],
                "actions": [
                    {"id": "open_identity_directory", "kind": "navigate", "url": f"{application}/identity", "evidence": ["capture:id:01"]},
                    {"id": "archive_audit_keychain", "kind": "click", "selectors": [{"kind": "text", "value": "Seal Keychain Snapshot"}], "evidence": ["capture:id:02"]},
                    {"id": "revoke_user_sessions", "kind": "click", "selectors": [{"kind": "text", "value": "Revoke Active Tokens"}], "side_effect": True, "evidence": ["capture:id:03"]},
                ],
            },
            {
                "open_identity_directory": "Open identity directory view",
                "archive_audit_keychain": "Freeze cryptographic hardware token history",
                "revoke_user_sessions": "Terminate offboarded employee access sessions",
            },
        ),
        (
            {
                "version": "1", "id": "wf_shipment_customs", "name": "Customs clearance workflow",
                "objective": "File export manifest after screening and tariff coding",
                "parameters": {}, "outputs": [], "risk": "write", "review_required": True,
                "evidence": ["trace:logistics"],
                "actions": [
                    {"id": "open_logistics_desk", "kind": "navigate", "url": f"{application}/logistics", "evidence": ["capture:log:01"]},
                    {"id": "verify_embargo_screening", "kind": "click", "selectors": [{"kind": "text", "value": "Sanctions Screening"}], "evidence": ["capture:log:02"]},
                    {"id": "attach_hs_tariff_code", "kind": "fill", "selectors": [{"kind": "label", "value": "Harmonized Code"}], "value": "847130", "evidence": ["capture:log:03"]},
                    {"id": "submit_export_manifest", "kind": "click", "selectors": [{"kind": "text", "value": "Submit Customs Declaration"}], "side_effect": True, "evidence": ["capture:log:04"]},
                ],
            },
            {
                "open_logistics_desk": "Open logistics dispatch desk",
                "verify_embargo_screening": "Check restricted party watchlist status",
                "attach_hs_tariff_code": "Enter commodity classification digits",
                "submit_export_manifest": "File international export shipment manifest",
            },
        ),
        (
            {
                "version": "1", "id": "wf_contract_renewal", "name": "Subscription renewal workflow",
                "objective": "Confirm annual renewal after seat audit and tier pricing",
                "parameters": {}, "outputs": [], "risk": "write", "review_required": True,
                "evidence": ["trace:subscriptions"],
                "actions": [
                    {"id": "open_subscriptions_view", "kind": "navigate", "url": f"{application}/subscriptions", "evidence": ["capture:sub:01"]},
                    {"id": "audit_seat_utilization", "kind": "read_text", "selectors": [{"kind": "label", "value": "Seat Meter"}], "output": "seats", "evidence": ["capture:sub:02"]},
                    {"id": "recalculate_tier_discount", "kind": "click", "selectors": [{"kind": "text", "value": "Apply Volume Tier"}], "evidence": ["capture:sub:03"]},
                    {"id": "renew_annual_agreement", "kind": "click", "selectors": [{"kind": "text", "value": "Confirm Renewal"}], "depends_on": ["audit_seat_utilization"], "side_effect": True, "evidence": ["capture:sub:04"]},
                ],
            },
            {
                "open_subscriptions_view": "Open subscriptions management view",
                "audit_seat_utilization": "Count active licensed seats in tenant",
                "recalculate_tier_discount": "Compute tiered pricing schedule",
                "renew_annual_agreement": "Finalize annual subscription contract renewal",
            },
        ),
    ]
    return [(Workflow.model_validate(data), explanations) for data, explanations in specs]


def query_plan(project: str, corpus: list[tuple[Workflow, dict[str, str]]]) -> list[dict]:
    """Define queries and expected relevant keys BEFORE running retrieval."""
    key_by_action = {}
    for workflow, explanations in corpus:
        _, rows = capability_rows(workflow, project, explanations)
        for row in rows:
            key_by_action[(workflow.id, row["action_id"])] = row["key"]

    raw_queries = [
        {
            "id": "q01_credit_refund_prereq",
            "query": "issue customer credit note refund balance",
            "category": "prerequisite_gain",
            "expected": [("wf_refund_credit", "post_credit_adjustment"), ("wf_refund_credit", "verify_tax_exemption_badge")],
        },
        {
            "id": "q02_vendor_payout_prereq",
            "query": "authorize supplier vendor payout wire transfer",
            "category": "prerequisite_gain",
            "expected": [("wf_vendor_payout", "release_supplier_disbursement"), ("wf_vendor_payout", "confirm_bank_iban_checksum")],
        },
        {
            "id": "q03_inventory_quarantine_prereq",
            "query": "quarantine defective warehouse inventory batch",
            "category": "prerequisite_gain",
            "expected": [("wf_inventory_quarantine", "quarantine_defective_lot"), ("wf_inventory_quarantine", "snapshot_temperature_gauge")],
        },
        {
            "id": "q04_access_revocation_prereq",
            "query": "revoke offboarded employee access sessions",
            "category": "prerequisite_gain",
            "expected": [("wf_access_revocation", "revoke_user_sessions"), ("wf_access_revocation", "archive_audit_keychain")],
        },
        {
            "id": "q05_export_manifest_multihop",
            "query": "file international export shipment customs declaration",
            "category": "multihop_prerequisite_gain",
            "expected": [
                ("wf_shipment_customs", "submit_export_manifest"),
                ("wf_shipment_customs", "attach_hs_tariff_code"),
                ("wf_shipment_customs", "verify_embargo_screening"),
            ],
        },
        {
            "id": "q06_subscription_renewal_branch",
            "query": "finalize annual subscription contract renewal",
            "category": "explicit_depends_on_gain",
            "expected": [
                ("wf_contract_renewal", "renew_annual_agreement"),
                ("wf_contract_renewal", "recalculate_tier_discount"),
                ("wf_contract_renewal", "audit_seat_utilization"),
            ],
        },
        {
            "id": "q07_root_billing_no_gain",
            "query": "open ledger workspace billing console",
            "category": "no_gain_root",
            "expected": [("wf_refund_credit", "open_billing_workspace")],
        },
        {
            "id": "q08_root_warehouse_no_gain",
            "query": "open warehouse terminal screen",
            "category": "no_gain_root",
            "expected": [("wf_inventory_quarantine", "open_warehouse_terminal")],
        },
        {
            "id": "q09_root_identity_no_gain",
            "query": "open identity directory view",
            "category": "no_gain_root",
            "expected": [("wf_access_revocation", "open_identity_directory")],
        },
        {
            "id": "q10_explicit_pair_no_gain",
            "query": "place lot hold quarantine defective batch and cold chain sensor thermal reading",
            "category": "no_gain_already_in_vector",
            "expected": [("wf_inventory_quarantine", "quarantine_defective_lot"), ("wf_inventory_quarantine", "snapshot_temperature_gauge")],
        },
    ]
    return [
        {
            "id": item["id"],
            "query": item["query"],
            "category": item["category"],
            "expected_keys": [key_by_action[pair] for pair in item["expected"]],
            "expected_actions": [action for _, action in item["expected"]],
        }
        for item in raw_queries
    ]


def evaluate(retrieval: CapabilityRetrieval, graph, project: str, isolated_project: str,
             application: str, corpus: list[tuple[Workflow, dict[str, str]]],
             plan: list[dict], *, limit: int = 4, traversal_depth: int = 2) -> dict:
    """Ingest synthetic corpus and evaluate vector-only vs GraphRAG retrieval."""
    revisions = []
    for workflow, explanations in corpus:
        revision = retrieval.learn(project, workflow, explanations)
        revisions.append({"workflow_id": workflow.id, "revision": revision, "actions": len(workflow.actions)})

    query_results = []
    for spec in plan:
        expected = spec["expected_keys"]
        result = retrieval.application_evidence(
            project, application, spec["query"], limit=limit, traversal_depth=traversal_depth,
        )
        vector_keys = [row["payload"]["key"] for row in result["vector_baseline"]]
        graph_keys = [row["key"] for row in result["evidence"]]
        vector_hits = sorted(set(vector_keys) & set(expected))
        graph_hits = sorted(set(graph_keys) & set(expected))
        vector_recall = round(len(vector_hits) / len(expected), 4)
        graph_recall = round(len(graph_hits) / len(expected), 4)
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
            "query": spec["query"],
            "category": spec["category"],
            "expected_keys": expected,
            "expected_actions": spec["expected_actions"],
            "vector_keys": vector_keys,
            "graph_keys": graph_keys,
            "vector_recall": vector_recall,
            "graph_recall": graph_recall,
            "recall_gain": round(graph_recall - vector_recall, 4),
            "graph_depths": [row.get("depth", 0) for row in result["evidence"]],
            "recovered_prerequisites": recovered_prerequisites,
            "provenance": provenance,
        })

    isolated_result = retrieval.application_evidence(
        isolated_project, application, plan[0]["query"], limit=limit, traversal_depth=traversal_depth,
    )
    foreign_seed = plan[0]["expected_keys"][0]
    neo4j_foreign_rows = graph.evidence(isolated_project, [foreign_seed], limit=limit, traversal_depth=traversal_depth)

    mean_vector_recall = round(sum(r["vector_recall"] for r in query_results) / len(query_results), 4)
    mean_graph_recall = round(sum(r["graph_recall"] for r in query_results) / len(query_results), 4)
    depth_ge_1_absent = sum(len(r["recovered_prerequisites"]) for r in query_results)
    max_depth = max((d for r in query_results for d in r["graph_depths"]), default=0)

    return {
        "status": "ok",
        "project": project,
        "isolated_project": isolated_project,
        "application": application,
        "limit": limit,
        "traversal_depth": traversal_depth,
        "corpus_workflows": revisions,
        "corpus_capability_count": sum(item["actions"] for item in revisions),
        "query_count": len(query_results),
        "mean_vector_recall": mean_vector_recall,
        "mean_graph_recall": mean_graph_recall,
        "mean_recall_gain": round(mean_graph_recall - mean_vector_recall, 4),
        "queries_with_gain": sum(1 for r in query_results if r["recall_gain"] > 0),
        "queries_without_gain": sum(1 for r in query_results if r["recall_gain"] <= 0),
        "max_depth_observed": max_depth,
        "depth_ge_1_absent_from_vector_count": depth_ge_1_absent,
        "isolation_check": {
            "isolated_project": isolated_project,
            "application_evidence_vector_count": len(isolated_result["vector_baseline"]),
            "application_evidence_graph_count": len(isolated_result["evidence"]),
            "neo4j_foreign_seed_rows": len(neo4j_foreign_rows),
        },
        "queries": query_results,
    }


def main():
    embeddings, vectors, graph = build_clients()
    graph.initialize()
    vectors.initialize()

    project = os.environ.get("WC_PROJECT", "graph-reconcile")
    isolated_project = os.environ.get("WC_ISOLATED_PROJECT", f"{project}-isolated")
    application = os.environ.get("WC_APPLICATION", DEFAULT_APPLICATION)
    limit = int(os.environ.get("WC_RETRIEVAL_LIMIT", "4"))
    traversal_depth = int(os.environ.get("WC_TRAVERSAL_DEPTH", "2"))

    corpus = synthetic_corpus(application)
    # Define expected relevant keys before executing any retrieval queries.
    plan = query_plan(project, corpus)
    retrieval = CapabilityRetrieval(graph, vectors)
    report = evaluate(
        retrieval, graph, project, isolated_project, application, corpus, plan,
        limit=limit, traversal_depth=traversal_depth,
    )
    report["embedding_batches"] = len(embeddings.usage_records)
    report["embedding_usage"] = embeddings.usage_records

    failures = []
    if report["query_count"] < 8:
        failures.append("fewer than 8 distinct queries")
    if report["depth_ge_1_absent_from_vector_count"] < 1:
        failures.append("no prerequisite reached at depth>=1 absent from vector results")
    if report["queries_without_gain"] < 1:
        failures.append("no zero-gain comparison query observed")
    if any(not item.get("provenance") for row in report["queries"] for item in row["provenance"]):
        failures.append("missing provenance on retrieval hit")
    iso = report["isolation_check"]
    if (
        iso["application_evidence_vector_count"] != 0
        or iso["application_evidence_graph_count"] != 0
        or iso["neo4j_foreign_seed_rows"] != 0
    ):
        failures.append("second project namespace returned non-zero rows")

    print(json.dumps(report, sort_keys=True))
    if failures:
        raise SystemExit("; ".join(failures))


if __name__ == "__main__":
    main()
