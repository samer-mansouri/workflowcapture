import pytest

from workflowcapture.knowledge.graph import capability_rows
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
