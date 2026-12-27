import pytest

from workflowcapture.retrieval.graphrag import CapabilityRetrieval


class Vectors:
    def search(self, project, query, limit, origin):
        assert (project, query, origin) == ("tenant-a", "save contact", "crm.example.test")
        return [{"payload": {"key": "tenant-a:save"}, "score": 0.91}]


class Graph:
    def query(self, statement, **parameters):
        assert parameters == {
            "project": "tenant-a", "application": "crm.example.test",
            "seeds": ["tenant-a:save"], "limit": 4,
        }
        assert "Application {project:$project, origin:$application}" in statement
        assert "REQUIRES*0..2" in statement
        assert "cap:Capability {project:$project}" in statement
        return [{
            "key": "tenant-a:save", "action": "save", "description": "Save contact",
            "origin": "crm.example.test", "project": "tenant-a", "depth": 0,
            "seed_keys": ["tenant-a:save"], "references": ["capture:event-3"],
            "selectors": [{"kind": "text", "value": "Save", "role": None}],
        }]


def test_application_evidence_is_comparable_and_provenance_preserving():
    result = CapabilityRetrieval(Graph(), Vectors()).application_evidence(
        "tenant-a", "crm.example.test", "save contact", limit=2,
    )
    assert result["vector_baseline"][0]["score"] == pytest.approx(0.91)
    assert result["evidence"][0]["score"] == pytest.approx(0.91)
    assert result["evidence"][0]["provenance"] == {
        "project": "tenant-a", "application": "crm.example.test", "origin": "crm.example.test",
        "references": ["capture:event-3"],
        "selectors": [{"kind": "text", "value": "Save", "role": None}], "depth": 0,
    }
    assert result["compilation_input"][0]["purpose"] == "compile"
    assert result["repair_input"][0]["purpose"] == "repair"
    assert result["compilation_input"][0]["provenance"]["project"] == "tenant-a"
    assert result["retrieval_trace"] == [
        {"key": "tenant-a:save", "vector_score": 0.91, "graph_score": None},
        {"key": "tenant-a:save", "vector_score": 0.91, "graph_score": 0.91, "depth": 0},
    ]


def test_application_evidence_rejects_unbounded_depth_and_missing_scope():
    retrieval = CapabilityRetrieval(Graph(), Vectors())
    with pytest.raises(ValueError):
        retrieval.application_evidence("tenant-a", "crm.example.test", "q", traversal_depth=4)
    with pytest.raises(ValueError):
        retrieval.application_evidence("", "crm.example.test", "q")


def test_application_evidence_promotes_depth_one_prerequisite_absent_from_vector_baseline():
    class MultiVectors:
        def search(self, project, query, limit, origin):
            assert limit == 2
            return [
                {"payload": {"key": "tenant-a:post"}, "score": 0.90},
                {"payload": {"key": "tenant-a:other"}, "score": 0.50},
            ]

    class MultiGraph:
        def query(self, statement, **parameters):
            assert parameters["seeds"] == ["tenant-a:post", "tenant-a:other"]
            assert parameters["limit"] == 4
            assert "CASE WHEN size($seeds) = 0" in statement
            return [
                {
                    "key": "tenant-a:post", "action": "post", "description": "Post credit",
                    "origin": "crm.example.test", "project": "tenant-a", "depth": 0,
                    "seed_keys": ["tenant-a:post"], "references": ["ev:2"], "selectors": [],
                },
                {
                    "key": "tenant-a:other", "action": "other", "description": "Other action",
                    "origin": "crm.example.test", "project": "tenant-a", "depth": 0,
                    "seed_keys": ["tenant-a:other"], "references": ["ev:9"], "selectors": [],
                },
                {
                    "key": "tenant-a:verify", "action": "verify", "description": "Verify tax seal",
                    "origin": "crm.example.test", "project": "tenant-a", "depth": 1,
                    "seed_keys": ["tenant-a:post"], "references": ["ev:1"], "selectors": [],
                },
            ]

    result = CapabilityRetrieval(MultiGraph(), MultiVectors()).application_evidence(
        "tenant-a", "crm.example.test", "post credit", limit=2,
    )
    assert [row["payload"]["key"] for row in result["vector_baseline"]] == ["tenant-a:post", "tenant-a:other"]
    assert [row["key"] for row in result["evidence"]] == ["tenant-a:post", "tenant-a:verify"]
    assert result["evidence"][1]["depth"] == 1
    assert result["evidence"][1]["provenance"]["references"] == ["ev:1"]
    assert result["evidence"][1]["score"] == pytest.approx(0.90 / 1.05)


def test_application_evidence_returns_empty_for_isolated_namespace():
    class EmptyVectors:
        def search(self, project, query, limit, origin):
            return []

    class EmptyGraph:
        def query(self, statement, **parameters):
            assert parameters["seeds"] == []
            return []

    result = CapabilityRetrieval(EmptyGraph(), EmptyVectors()).application_evidence(
        "tenant-isolated", "crm.example.test", "post credit", limit=2,
    )
    assert result["vector_baseline"] == []
    assert result["evidence"] == []
    assert result["retrieval_trace"] == []


def test_real_corpus_and_frozen_query_plan_exclude_synthetic_app():
    from pathlib import Path

    from infrastructure.retrieval.evaluate_live import (
        DEFAULT_PROJECT,
        DOLI_APPLICATION,
        ESPO_APPLICATION,
        load_query_plan,
        load_real_corpus,
    )

    corpus = load_real_corpus()
    assert len(corpus) >= 5
    apps = {item["application"] for item in corpus}
    assert apps == {DOLI_APPLICATION, ESPO_APPLICATION}
    assert "synthetic-ops.example.test" not in Path("infrastructure/retrieval/evaluate_live.py").read_text()

    sha256, plan = load_query_plan(DEFAULT_PROJECT, corpus)
    assert len(sha256) == 64
    assert len(plan) >= 10
    assert {item["application"] for item in plan} == {DOLI_APPLICATION, ESPO_APPLICATION}
    assert all(item["expected_keys"] for item in plan)


def test_evaluate_reports_recall_precision_rank_outcomes_and_isolation():
    from infrastructure.retrieval.evaluate_live import (
        DOLI_APPLICATION,
        ESPO_APPLICATION,
        evaluate,
    )
    from workflowcapture.knowledge.graph import capability_rows
    from workflowcapture.schema import Workflow

    wf_a = Workflow.model_validate({
        "version": "1", "id": "wf_a", "name": "Dolibarr test workflow",
        "objective": "Search and open record", "parameters": {}, "outputs": [],
        "risk": "read", "review_required": False, "evidence": ["ev:a"],
        "actions": [
            {"id": "open_list", "kind": "navigate", "url": f"{DOLI_APPLICATION}/list.php", "evidence": ["ev:1"]},
            {"id": "fill_search", "kind": "fill", "selectors": [{"kind": "css", "value": "#q"}], "value": "x", "side_effect": False, "evidence": ["ev:2"]},
            {"id": "submit_search", "kind": "click", "selectors": [{"kind": "text", "value": "Search"}], "side_effect": False, "evidence": ["ev:3"]},
        ],
    })
    wf_b = Workflow.model_validate({
        "version": "1", "id": "wf_b", "name": "EspoCRM test workflow",
        "objective": "Open account", "parameters": {}, "outputs": [],
        "risk": "write", "review_required": True, "evidence": ["ev:b"],
        "actions": [
            {"id": "open_home", "kind": "navigate", "url": f"{ESPO_APPLICATION}/", "evidence": ["ev:4"]},
            {"id": "edit_account", "kind": "click", "selectors": [{"kind": "text", "value": "Edit"}], "side_effect": False, "evidence": ["ev:5"]},
            {"id": "click_save", "kind": "click", "selectors": [{"kind": "text", "value": "Save"}], "side_effect": True, "evidence": ["ev:6"]},
        ],
    })
    corpus = [
        {"label": "wf_a", "source": "test", "application": DOLI_APPLICATION, "workflow": wf_a, "explanations": {}},
        {"label": "wf_b", "source": "test", "application": ESPO_APPLICATION, "workflow": wf_b, "explanations": {}},
    ]
    _, rows_a = capability_rows(wf_a, "proj-a")
    _, rows_b = capability_rows(wf_b, "proj-a")
    key_a = {r["action_id"]: r["key"] for r in rows_a}
    key_b = {r["action_id"]: r["key"] for r in rows_b}

    plan = [
        {
            "id": "q_win", "application": DOLI_APPLICATION, "query": "search list",
            "expected": [("wf_a", "fill_search"), ("wf_a", "open_list")],
            "expected_keys": [key_a["fill_search"], key_a["open_list"]],
            "expected_actions": ["fill_search", "open_list"],
        },
        {
            "id": "q_loss", "application": ESPO_APPLICATION, "query": "save account",
            "expected": [("wf_b", "click_save")],
            "expected_keys": [key_b["click_save"]],
            "expected_actions": ["click_save"],
        },
    ]

    class FakeVectors:
        def search(self, project, query, limit, origin):
            if project != "proj-a":
                return []
            if origin == DOLI_APPLICATION:
                return [
                    {"payload": {"key": key_a["fill_search"]}, "score": 0.9},
                    {"payload": {"key": key_a["submit_search"]}, "score": 0.4},
                ][:limit]
            return [
                {"payload": {"key": key_b["edit_account"]}, "score": 0.8},
                {"payload": {"key": key_b["click_save"]}, "score": 0.6},
                {"payload": {"key": key_b["open_home"]}, "score": 0.5},
            ][:limit]

    class FakeGraph:
        def __init__(self):
            self.learned = []

        def learn(self, project, workflow, explanations=None):
            rev, rows = capability_rows(workflow, project, explanations)
            self.learned.append((project, workflow.id))
            return rev, rows

        def query(self, statement, **parameters):
            if "count(r) AS requires_edges" in statement:
                return [{"requires_edges": 3}]
            project = parameters["project"]
            if project != "proj-a":
                return []
            app = parameters["application"]
            if app == DOLI_APPLICATION:
                return [
                    {"key": key_a["fill_search"], "action": "fill_search", "description": "fill",
                     "origin": DOLI_APPLICATION, "project": project, "depth": 0,
                     "seed_keys": [key_a["fill_search"]], "references": ["ev:2"], "selectors": []},
                    {"key": key_a["open_list"], "action": "open_list", "description": "open",
                     "origin": DOLI_APPLICATION, "project": project, "depth": 1,
                     "seed_keys": [key_a["fill_search"]], "references": ["ev:1"], "selectors": []},
                ]
            # Depth-1 prerequisite open_home (0.8/1.05 = 0.7619) outranks expected click_save (0.6).
            return [
                {"key": key_b["edit_account"], "action": "edit_account", "description": "edit",
                 "origin": ESPO_APPLICATION, "project": project, "depth": 0,
                 "seed_keys": [key_b["edit_account"]], "references": ["ev:5"], "selectors": []},
                {"key": key_b["open_home"], "action": "open_home", "description": "open",
                 "origin": ESPO_APPLICATION, "project": project, "depth": 1,
                 "seed_keys": [key_b["edit_account"]], "references": ["ev:4"], "selectors": []},
                {"key": key_b["click_save"], "action": "click_save", "description": "save",
                 "origin": ESPO_APPLICATION, "project": project, "depth": 0,
                 "seed_keys": [key_b["click_save"]], "references": ["ev:6"], "selectors": []},
            ]

        def evidence(self, project, seeds, limit=8, traversal_depth=2):
            return []

    class FakeRetrieval(CapabilityRetrieval):
        def learn(self, project, workflow, explanations=None):
            rev, _ = self.graph.learn(project, workflow, explanations)
            return rev

    graph = FakeGraph()
    report = evaluate(
        FakeRetrieval(graph, FakeVectors()), graph, "proj-a", "proj-isolated",
        corpus, plan, query_plan_sha256="a" * 64, limit=3, traversal_depth=2,
    )
    assert report["recall_wins"] == 1
    assert report["recall_losses"] == 0
    assert report["rank_wins"] == 1
    assert report["rank_losses"] == 1
    assert report["queries"][0]["recall_outcome"] == "win"
    assert report["queries"][1]["rank_outcome"] == "loss"
    assert report["queries"][1]["expected_ranks"] == [
        {"key": key_b["click_save"], "action": "click_save", "vector_rank": 2, "graph_rank": 3}
    ]
    assert report["isolation_check"]["doli_graph_count"] == 0
    assert report["isolation_check"]["populated_second_project_espo_graph_count"] == 0
