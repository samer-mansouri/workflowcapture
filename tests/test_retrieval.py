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
