import pytest

from workflowcapture.knowledge.graph import Neo4jKnowledge, capability_rows
from workflowcapture.retrieval.graphrag import CapabilityRetrieval
from workflowcapture.schema import Workflow


def workflow():
    return Workflow.model_validate({
        "version": "1", "id": "demo", "name": "Update a contact", "objective": "Update contact details",
        "parameters": {}, "outputs": [], "risk": "write", "review_required": True, "evidence": ["capture"],
        "actions": [
            {"id": "open", "kind": "navigate", "url": "https://crm.example.test/list", "evidence": ["event 1"]},
            {"id": "fill_name", "kind": "fill", "selectors": [{"kind": "label", "value": "Name"}], "value": "Ada", "evidence": ["event 2"]},
            {"id": "save", "kind": "click", "selectors": [{"kind": "text", "value": "Save"}], "side_effect": True},
        ],
    })


def test_capability_rows_are_stable_and_include_origin_evidence_and_dependencies():
    revision, rows = capability_rows(workflow(), "demo", {"fill_name": "Enter the contact name"})
    assert len(revision) == 64
    assert [row["action_id"] for row in rows] == ["open", "fill_name", "save"]
    assert rows[0]["origin"] == "https://crm.example.test"
    assert rows[1]["description"].endswith("Enter the contact name")
    assert rows[1]["evidence"] == ["event 2"]
    assert rows[2]["depends"] == [f"{revision}:fill_name"]
    assert capability_rows(workflow(), "demo")[0] == revision


def test_retrieval_fuses_vector_scores_with_expanded_graph_evidence():
    class Vectors:
        def search(self, project, query, limit, origin):
            return [{"payload": {"key": "seed"}, "score": 0.8}]

    class Graph:
        def evidence(self, project, seeds, limit):
            assert (project, seeds) == ("demo", ["seed"])
            return [
                {"key": "seed", "depth": 0, "seed_keys": ["seed"], "references": [], "prerequisites": []},
                {"key": "required", "depth": 1, "seed_keys": ["seed"], "references": ["event 1"], "prerequisites": []},
            ]

    result = CapabilityRetrieval(Graph(), Vectors()).retrieve("demo", "contact name")
    assert [item["key"] for item in result["evidence"]] == ["seed", "required"]
    assert result["evidence"][1]["vector_score"] == pytest.approx(0.8)
    assert result["evidence"][1]["score"] == pytest.approx(0.8 / 1.05 + 0.025)


def test_graph_expansion_is_bounded_and_tenant_scoped():
    calls = []

    class Graph(Neo4jKnowledge):
        def __init__(self):
            pass

        def query(self, statement, **parameters):
            calls.append((statement, parameters))
            return [{"key": "demo:required", "project": "demo", "depth": 1}]

    result = Graph().evidence("demo", ["demo:seed"], limit=4, traversal_depth=2)
    assert result[0]["project"] == "demo"
    statement, parameters = calls[0]
    assert "REQUIRES*0..2" in statement
    assert "seed:Capability {key:seed_key, project:$project}" in statement
    assert "WHERE cap.project=$project" in statement
    assert parameters == {"project": "demo", "seeds": ["demo:seed"], "limit": 4}


def test_graph_rejects_foreign_project_seed_before_query():
    class Graph(Neo4jKnowledge):
        def __init__(self):
            self.called = False
            self.last_call = None

        def query(self, statement, **parameters):
            self.called = True
            self.last_call = (statement, parameters)
            return []

    graph = Graph()
    # The project predicate is enforced in Cypher, so a foreign key returns no rows.
    assert graph.evidence("demo", ["other:seed"]) == []
    assert graph.called
    statement, parameters = graph.last_call
    assert "seed:Capability {key:seed_key, project:$project}" in statement
    assert parameters["project"] == "demo"
    assert parameters["seeds"] == ["other:seed"]


def test_retrieval_fuses_vector_scores_with_graph_evidence():
    class Vectors:
        def search(self, project, query, limit, origin):
            return [
                {"payload": {"key": "a"}, "score": 0.8},
                {"payload": {"key": "b"}, "score": 0.81},
            ]

    class Graph:
        def evidence(self, project, seeds, limit):
            assert seeds == ["a", "b"]
            return [
                {"key": "a", "references": ["event 2"], "prerequisites": []},
                {"key": "b", "references": [], "prerequisites": []},
            ]

    result = CapabilityRetrieval(Graph(), Vectors()).retrieve("demo", "contact name")
    assert result["vector_baseline"][0]["payload"]["key"] == "a"
    assert result["evidence"][0]["key"] == "a"
    assert result["evidence"][0]["score"] == pytest.approx(0.825)
    assert result["evidence"][0]["vector_score"] == pytest.approx(0.8)


def test_capability_rows_and_graph_persist_and_return_kind_and_side_effect():
    _, rows = capability_rows(workflow(), "demo")
    by_id = {row["action_id"]: row for row in rows}
    assert by_id["fill_name"]["kind"] == "fill"
    assert by_id["fill_name"]["side_effect"] is False
    assert by_id["save"]["kind"] == "click"
    assert by_id["save"]["side_effect"] is True

    calls = []

    class Graph(Neo4jKnowledge):
        def __init__(self):
            pass

        def query(self, statement, **parameters):
            calls.append((statement, parameters))
            return []

    graph = Graph()
    graph.learn("demo", workflow())
    learn_statement, learn_params = calls[0]
    assert "cap.side_effect=row.side_effect" in learn_statement
    assert learn_params["rows"][1]["side_effect"] is False
    assert learn_params["rows"][2]["side_effect"] is True

    graph.evidence("demo", ["seed"])
    ev_statement, _ = calls[1]
    assert "cap.kind AS kind" in ev_statement
    assert "cap.side_effect AS side_effect" in ev_statement
    assert "coalesce" not in ev_statement.lower()
