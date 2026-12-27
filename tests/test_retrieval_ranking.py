"""Unit tests for deterministic GraphRAG ranking, origin inheritance, and version collapsing."""

from __future__ import annotations

import pytest

import workflowcapture.retrieval.graphrag as graphrag_mod
from benchmarks.espocrm.espocrm_benchmark import workflow as espo_benchmark_workflow
from workflowcapture.knowledge.graph import Neo4jKnowledge, capability_rows
from workflowcapture.retrieval.graphrag import CapabilityRetrieval, OpenAIEmbeddings, QdrantCapabilities
from workflowcapture.schema import Workflow


def test_capability_rows_inherits_last_known_origin_for_templated_navigate_urls():
    wf = Workflow.model_validate({
        "version": "1",
        "id": "templated_nav",
        "name": "Templated Navigation",
        "objective": "Verify templated navigate origin inheritance",
        "parameters": {
            "target_url": {"type": "string", "required": True},
            "item_id": {"type": "string", "required": True},
            "host": {"type": "string", "required": True},
        },
        "outputs": [],
        "risk": "write",
        "review_required": True,
        "actions": [
            {"id": "open_login", "kind": "navigate", "url": "https://app1.example.test/login"},
            {"id": "open_templated", "kind": "navigate", "url": "${target_url}"},
            {"id": "click_edit", "kind": "click", "selectors": [{"kind": "text", "value": "Edit"}], "side_effect": False},
            {"id": "open_templated_host", "kind": "navigate", "url": "https://${host}/view"},
            {"id": "open_concrete_app2", "kind": "navigate", "url": "https://app2.example.test/item?id=${item_id}"},
            {"id": "save_item", "kind": "click", "selectors": [{"kind": "text", "value": "Save"}], "side_effect": True},
        ],
    })
    _, rows = capability_rows(wf, "tenant-a")
    origins = {row["action_id"]: row["origin"] for row in rows}
    assert origins == {
        "open_login": "https://app1.example.test",
        "open_templated": "https://app1.example.test",
        "click_edit": "https://app1.example.test",
        "open_templated_host": "https://app1.example.test",
        "open_concrete_app2": "https://app2.example.test",
        "save_item": "https://app2.example.test",
    }

    # EspoCRM benchmark workflow uses ${account_url}; all 11 actions should inherit http://127.0.0.1:18682.
    _, espo_rows = capability_rows(espo_benchmark_workflow("http://127.0.0.1:18682"), "tenant-a")
    assert all(row["origin"] == "http://127.0.0.1:18682" for row in espo_rows)


def test_capability_rows_does_not_inherit_origin_for_unsafe_or_credentialed_urls():
    wf = Workflow.model_validate({
        "version": "1",
        "id": "unsafe_nav",
        "name": "Unsafe Navigation",
        "objective": "Verify unsafe URLs reset origin",
        "parameters": {"host": {"type": "string", "required": True}},
        "outputs": [],
        "risk": "read",
        "review_required": False,
        "actions": [
            {"id": "open_app", "kind": "navigate", "url": "https://app.example.test/home"},
            {"id": "bad_cred", "kind": "navigate", "url": "https://user:secret@evil.test/steal"},
            {"id": "open_again", "kind": "navigate", "url": "https://app.example.test/ok"},
            {"id": "bad_cred_tmpl", "kind": "navigate", "url": "https://user@${host}/steal"},
            {"id": "open_again2", "kind": "navigate", "url": "https://app.example.test/ok2"},
            {"id": "bad_scheme", "kind": "navigate", "url": "javascript:alert(1)"},
        ],
    })
    _, rows = capability_rows(wf, "tenant-a")
    origins = {row["action_id"]: row["origin"] for row in rows}
    assert origins["open_app"] == "https://app.example.test"
    assert origins["bad_cred"] == ""
    assert origins["open_again"] == "https://app.example.test"
    assert origins["bad_cred_tmpl"] == ""
    assert origins["open_again2"] == "https://app.example.test"
    assert origins["bad_scheme"] == ""


def test_same_score_neighbours_ordered_by_own_vector_similarity_depth_edge_type_then_key():
    class Vectors:
        def search(self, project, query, limit, origin):
            return [{"payload": {"key": "00_seed"}, "score": 0.90}]

        def scores_for_keys(self, project, query, keys, origin=None):
            assert set(keys) >= {"aaa_low_vec", "zzz_high_vec", "bbb_tie_depth2", "ccc_tie_depth1_rel", "ddd_tie_depth1_req"}
            return {
                "zzz_high_vec": 0.65,
                "aaa_low_vec": 0.40,
                "bbb_tie_depth2": 0.50,
                "ccc_tie_depth1_rel": 0.50,
                "ddd_tie_depth1_req": 0.50,
            }

    class Graph:
        def query(self, statement, **parameters):
            # Force all non-seed nodes to inherit the exact same score via explicit score/seed_hits test,
            # while testing own_vector_score -> depth -> edge_type -> key ordering.
            return [
                {
                    "key": "00_seed", "action": "seed", "description": "seed",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["00_seed"],
                    "seed_hits": [{"seed_key": "00_seed", "depth": 0, "edge_type": ""}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "aaa_low_vec", "action": "a", "description": "low vec",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 1, "edge_type": "REQUIRES", "seed_keys": ["00_seed"],
                    "seed_hits": [{"seed_key": "00_seed", "depth": 1, "edge_type": "REQUIRES"}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "zzz_high_vec", "action": "z", "description": "high vec",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 1, "edge_type": "REQUIRES", "seed_keys": ["00_seed"],
                    "seed_hits": [{"seed_key": "00_seed", "depth": 1, "edge_type": "REQUIRES"}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "bbb_tie_depth2", "action": "b", "description": "depth 2 tie",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 2, "edge_type": "REQUIRES", "seed_keys": ["00_seed"],
                    "seed_hits": [{"seed_key": "00_seed", "depth": 1, "edge_type": "REQUIRES"}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "ccc_tie_depth1_rel", "action": "c", "description": "edge RELATED",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 1, "edge_type": "RELATED", "seed_keys": ["00_seed"],
                    "seed_hits": [{"seed_key": "00_seed", "depth": 1, "edge_type": "RELATED"}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "ddd_tie_depth1_req", "action": "d", "description": "edge REQUIRES",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 1, "edge_type": "REQUIRES", "seed_keys": ["00_seed"],
                    "seed_hits": [{"seed_key": "00_seed", "depth": 1, "edge_type": "REQUIRES"}],
                    "references": [], "selectors": [],
                },
            ]

    result = CapabilityRetrieval(Graph(), Vectors()).application_evidence(
        "tenant-a", "https://app.test", "find actions", limit=6,
    )
    keys = [row["key"] for row in result["evidence"]]
    assert keys == [
        "00_seed",
        "zzz_high_vec",       # highest own_vector_score (0.65) beats aaa_low_vec despite zzz > aaa
        "ddd_tie_depth1_req", # own_vector_score 0.50, depth 1, edge_type REQUIRES beats RELATED
        "ccc_tie_depth1_rel", # own_vector_score 0.50, depth 1, edge_type RELATED beats depth 2
        "bbb_tie_depth2",     # own_vector_score 0.50, depth 2
        "aaa_low_vec",        # lowest own_vector_score (0.40)
    ]


def test_seed_reachable_at_depth_one_from_higher_seed_takes_depth_one_discount():
    class Vectors:
        def search(self, project, query, limit, origin):
            return [
                {"payload": {"key": "k_high"}, "score": 0.90},
                {"payload": {"key": "k_mid"}, "score": 0.88},
                {"payload": {"key": "k_low"}, "score": 0.70},
            ]

    class Graph:
        def query(self, statement, **parameters):
            return [
                {
                    "key": "k_high", "action": "high", "description": "high",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["k_high"],
                    "seed_hits": [{"seed_key": "k_high", "depth": 0, "edge_type": ""}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "k_mid", "action": "mid", "description": "mid",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["k_mid"],
                    "seed_hits": [{"seed_key": "k_mid", "depth": 0, "edge_type": ""}],
                    "references": [], "selectors": [],
                },
                {
                    "key": "k_low", "action": "low", "description": "low",
                    "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["k_high", "k_low"],
                    "seed_hits": [
                        {"seed_key": "k_low", "depth": 0, "edge_type": ""},
                        {"seed_key": "k_high", "depth": 1, "edge_type": "REQUIRES"},
                    ],
                    "references": [], "selectors": [],
                },
            ]

    result = CapabilityRetrieval(Graph(), Vectors()).application_evidence(
        "tenant-a", "https://app.test", "q", limit=3,
    )
    # k_low gets 0.90 / 1.05 = 0.8571 from k_high at depth 1, so k_mid (0.88) remains rank 2.
    assert [row["key"] for row in result["evidence"]] == ["k_high", "k_mid", "k_low"]
    assert result["evidence"][2]["score"] == pytest.approx(0.90 / 1.05)


def test_collapses_workflow_action_versions_keeping_latest_and_provenance_without_crossing_boundaries():
    class Vectors:
        def search(self, project, query, limit, origin):
            return [
                {"payload": {"key": "rev1:save"}, "score": 0.92},
                {"payload": {"key": "rev2:save"}, "score": 0.89},
                {"payload": {"key": "other_origin:save"}, "score": 0.86},
                {"payload": {"key": "other_wf:save"}, "score": 0.84},
            ]

    class Graph:
        def evidence(self, project, seeds, limit):
            return [
                {
                    "key": "rev1:save", "action": "save", "workflow_id": "wf_contact",
                    "workflow_version": "1", "learned_order": 100, "learned_at": "2026-12-27T10:00:00+00:00",
                    "description": "Save contact v1", "origin": "https://app-a.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["rev1:save"],
                    "prerequisites": [], "references": ["ev:v1"],
                    "selectors": [{"kind": "css", "value": "#old", "role": None}],
                },
                {
                    "key": "rev2:save", "action": "save", "workflow_id": "wf_contact",
                    "workflow_version": "1", "learned_order": 200, "learned_at": "2026-12-27T10:01:00+00:00",
                    "description": "Save contact v2", "origin": "https://app-a.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["rev2:save"],
                    "prerequisites": [], "references": ["ev:v2"],
                    "selectors": [{"kind": "role", "value": "Save", "role": "button"}],
                },
                {
                    # Same project, workflow_id, action, but DIFFERENT origin -> must NOT collapse.
                    "key": "other_origin:save", "action": "save", "workflow_id": "wf_contact",
                    "workflow_version": "1", "learned_order": 50, "learned_at": "2026-12-27T09:59:00+00:00",
                    "description": "Save contact on app B", "origin": "https://app-b.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["other_origin:save"],
                    "prerequisites": [], "references": ["ev:appb"],
                    "selectors": [{"kind": "text", "value": "Save", "role": None}],
                },
                {
                    # Same project, origin, action, but DIFFERENT workflow_id -> must NOT collapse.
                    "key": "other_wf:save", "action": "save", "workflow_id": "wf_lead",
                    "workflow_version": "1", "learned_order": 50, "learned_at": "2026-12-27T09:59:00+00:00",
                    "description": "Save lead", "origin": "https://app-a.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["other_wf:save"],
                    "prerequisites": [], "references": ["ev:lead"],
                    "selectors": [{"kind": "text", "value": "Save Lead", "role": None}],
                },
            ]

    res = CapabilityRetrieval(Graph(), Vectors()).retrieve("tenant-a", "save contact", limit=4)
    keys = [item["key"] for item in res["evidence"]]
    assert keys == ["rev2:save", "other_origin:save", "other_wf:save"]
    assert res["evidence"][0]["references"] == ["ev:v2"]
    assert res["evidence"][0]["selectors"] == [{"kind": "role", "value": "Save", "role": "button"}]


def test_collapses_explicit_numeric_versions_in_application_evidence_preserving_provenance():
    class Vectors:
        def search(self, project, query, limit, origin):
            return [
                {"payload": {"key": "rev1:save"}, "score": 0.91},
                {"payload": {"key": "rev10:save"}, "score": 0.88},
                {"payload": {"key": "rev2:save"}, "score": 0.90},
            ]

    class Graph:
        def query(self, statement, **parameters):
            return [
                {
                    "key": "rev1:save", "action": "save", "workflow_id": "wf_x",
                    "workflow_version": "1", "learned_order": 300,
                    "description": "v1", "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["rev1:save"],
                    "references": ["ev:v1"], "selectors": [{"kind": "text", "value": "v1", "role": None}],
                },
                {
                    "key": "rev2:save", "action": "save", "workflow_id": "wf_x",
                    "workflow_version": "2", "learned_order": 400,
                    "description": "v2", "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["rev2:save"],
                    "references": ["ev:v2"], "selectors": [{"kind": "text", "value": "v2", "role": None}],
                },
                {
                    "key": "rev10:save", "action": "save", "workflow_id": "wf_x",
                    "workflow_version": "10", "learned_order": 100,
                    "description": "v10", "origin": "https://app.test", "project": "tenant-a",
                    "depth": 0, "edge_type": "", "seed_keys": ["rev10:save"],
                    "references": ["ev:v10"], "selectors": [{"kind": "text", "value": "v10", "role": None}],
                },
            ]

    res = CapabilityRetrieval(Graph(), Vectors()).application_evidence(
        "tenant-a", "https://app.test", "save", limit=3,
    )
    assert len(res["evidence"]) == 1
    kept = res["evidence"][0]
    assert kept["key"] == "rev10:save"
    assert kept["provenance"]["references"] == ["ev:v10"]
    assert kept["provenance"]["selectors"] == [{"kind": "text", "value": "v10", "role": None}]


def test_qdrant_scores_for_keys_reuses_cached_query_vector_and_scopes_tenant(monkeypatch):
    embed_calls = []
    qdrant_calls = []

    class FakeEmbeddings(OpenAIEmbeddings):
        def __init__(self):
            self.model = "text-embedding-3-small"
            self.dimensions = 16
            self.usage_records = []

        def embed(self, texts):
            embed_calls.append(list(texts))
            return [[0.1] * 16 for _ in texts]

    def fake_request_json(url, *, method="GET", payload=None, headers=None, timeout=15):
        qdrant_calls.append((url, method, payload))
        must = payload["filter"]["must"]
        if any(clause.get("key") == "key" for clause in must):
            return {"result": {"points": [{"payload": {"key": "k2"}, "score": 0.77}]}}
        return {"result": {"points": [{"payload": {"key": "k1"}, "score": 0.91}]}}

    monkeypatch.setattr(graphrag_mod, "request_json", fake_request_json)
    vectors = QdrantCapabilities("http://127.0.0.1:17333", "test-key", FakeEmbeddings())

    baseline = vectors.search("proj-1", "find item", limit=4, origin="https://app.test")
    assert len(baseline) == 1
    assert len(embed_calls) == 1

    extra = vectors.scores_for_keys("proj-1", "find item", ["k2"], origin="https://app.test")
    assert extra == {"k2": 0.77}
    # Reused cached embedding vector without a second OpenAI call.
    assert len(embed_calls) == 1
    must = qdrant_calls[1][2]["filter"]["must"]
    assert {"key": "project", "match": {"value": "proj-1"}} in must
    assert {"key": "origin", "match": {"value": "https://app.test"}} in must
    assert {"key": "key", "match": {"any": ["k2"]}} in must


def test_neo4j_learn_sets_monotonic_learned_order_and_preserves_cypher_constraints():
    calls = []

    class Graph(Neo4jKnowledge):
        def __init__(self):
            pass

        def query(self, statement, **parameters):
            calls.append((statement, parameters))
            return []

    wf = Workflow.model_validate({
        "version": "1", "id": "wf1", "name": "Demo", "objective": "Demo",
        "parameters": {}, "outputs": [], "risk": "read", "review_required": False,
        "actions": [{"id": "open", "kind": "navigate", "url": "https://app.test/"}],
    })
    graph = Graph()
    graph.learn("proj-a", wf)
    graph.learn("proj-a", wf, workflow_version=2)
    assert calls[0][1]["learned_order"] < calls[1][1]["learned_order"]
    assert calls[0][1]["version"] == "1"
    assert calls[1][1]["version"] == "2"

    graph.evidence("proj-a", ["seed"])
    ev_stmt = calls[2][0]
    assert "coalesce" not in ev_stmt.lower()
    assert "all_rev.project = $project" in ev_stmt
    assert "latest_cand.origin = cap.origin" in ev_stmt
