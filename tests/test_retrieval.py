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
