import pytest

from workflowcapture.knowledge.graph import Neo4jKnowledge, observation_rows, outcome_row


def test_observation_rows_are_stable_and_strip_query_and_credentials():
    item = {"url": "https://example.test/form?token=redacted", "selector": "label", "kind": "label", "text": "  Customer   name  "}
    first = observation_rows("tenant", [item])[0]
    second = observation_rows("tenant", [item])[0]
    assert first["key"] == second["key"]
    assert first["url"] == "https://example.test/form"
    assert first["origin"] == "https://example.test"
    assert "token" not in first["url"]
    assert first["text"] == "Customer name"
    assert "secret" not in repr(first)


def test_outcome_key_is_repeatable_for_same_run_action_status():
    first = outcome_row("tenant", "run-1", status="failed", action_id="save", detail="timeout")
    second = outcome_row("tenant", "run-1", status="failed", action_id="save", detail="different")
    assert first["key"] == second["key"]
    assert first["project"] == "tenant"
    with pytest.raises(ValueError):
        outcome_row("tenant", "run-1", status="unknown")


def test_observe_and_outcome_queries_are_repeatable_and_tenant_scoped():
    calls = []

    class Graph(Neo4jKnowledge):
        def __init__(self):
            pass

        def query(self, statement, **parameters):
            calls.append((statement, parameters))
            return []

    graph = Graph()
    observations = [{"url": "https://crm.example.test/contact", "selector": "Name", "kind": "label", "capability_key": "tenant:cap"}]
    graph.observe_pages("tenant", observations)
    graph.observe_pages("tenant", observations)
    row = graph.record_outcome("tenant", "run-1", status="succeeded", workflow_id="wf", evidence=["event-1"])
    result = graph.outcomes("tenant", "run-1")
    assert row["status"] == "succeeded"
    assert result == []
    assert len(calls) == 6
    page_query, page_params = calls[0]
    assert "MERGE (page:Page" in page_query
    assert "row.project" in page_query
    assert page_params["rows"][0]["project"] == "tenant"
    link_query, link_params = calls[1]
    assert "project:row.project" in link_query
    assert link_params["rows"][0]["capability_key"] == "tenant:cap"
    outcome_query, outcome_params = calls[4]
    assert "MERGE (run:Run" in outcome_query
    assert "row.project" in outcome_query
    assert outcome_params["row"]["project"] == "tenant"
    retrieval_query, retrieval_params = calls[5]
    assert "project:$project" in retrieval_query
    assert retrieval_params == {"project": "tenant", "run_id": "run-1", "limit": 20}
    assert retrieval_params == {"project": "tenant", "run_id": "run-1", "limit": 20}
