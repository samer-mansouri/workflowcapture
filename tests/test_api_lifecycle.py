from __future__ import annotations

import tempfile

from fastapi.testclient import TestClient

from workflowcapture.api.app import create_app
from workflowcapture.api.store import Store


def _workflow(workflow_id: str = "demo", name: str = "Demo", *, risk: str = "read") -> dict:
    return {
        "version": "1",
        "id": workflow_id,
        "name": name,
        "objective": "Test workflow",
        "parameters": {"customer_name": {"type": "string", "required": True, "min_length": 1}},
        "outputs": [],
        "actions": [
            {"id": "go", "kind": "navigate", "url": "http://127.0.0.1:18681/societe/list.php"},
            {
                "id": "fill_customer",
                "kind": "fill",
                "selectors": [{"kind": "label", "value": "Name"}],
                "value": "${customer_name}",
                "side_effect": False,
                "evidence": ["event 2"],
            },
        ],
        "evidence": ["event 1", "event 2"],
        "risk": risk,
        "review_required": risk == "write",
    }


def _raw_recording(recording_id: str = "rec-1") -> dict:
    return {
        "version": "1",
        "id": recording_id,
        "events": [
            {
                "kind": "navigate",
                "url": "https://user:supersecret@example.test/login?token=tok123&code=oauth-code&page=1#Account/view/7?access_token=frag-secret",
                "timestamp": 100.5,
                "context": {"navigation_source": "native", "auth_token": "leak"},
            },
            {
                "kind": "fill",
                "url": "https://example.test/login",
                "timestamp": 101.0,
                "selectors": [{"kind": "label", "value": "Password"}],
                "value": "MySecretPass!",
            },
            {
                "kind": "fill",
                "url": "https://example.test/form",
                "timestamp": 102.0,
                "selectors": [{"kind": "label", "value": "Customer"}],
                "value": "Alder Ridge Labs",
            },
            {
                "kind": "click",
                "url": "https://example.test/form",
                "timestamp": 103.0,
                "selectors": [{"kind": "role", "role": "button", "value": "Save"}],
            },
            {
                "kind": "observe",
                "url": "https://example.test/form",
                "timestamp": 104.0,
                "selectors": [{"kind": "css", "value": "#customer-view"}],
                "value": "Alder Ridge Labs",
            },
            {
                "kind": "observe",
                "url": "https://example.test/form",
                "timestamp": 105.0,
                "selectors": [{"kind": "css", "value": "#token-view"}],
                "value": "Bearer leaked_tok_12345",
            },
        ],
    }


def _make_store() -> tuple[Store, tempfile.NamedTemporaryFile]:
    db = tempfile.NamedTemporaryFile(suffix=".db")
    store = Store("sqlite:///" + db.name)
    store.add_project("p1", "Project One", "test-api-key-000001")
    store.add_project("p2", "Project Two", "test-api-key-000002")
    return store, db


def _headers(project_id: str = "p1", key: str = "test-api-key-000001") -> dict[str, str]:
    return {"X-Project-ID": project_id, "Authorization": f"Bearer {key}"}


def test_raw_recording_redacts_lists_gets_and_enforces_size_and_project_scope():
    store, db = _make_store()
    client = TestClient(create_app(store))

    created = client.post(
        "/v1/recordings/raw",
        headers=_headers("p1", "test-api-key-000001"),
        json={"name": "Login + Customer", "recording": _raw_recording()},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["recording_id"] == "rec-1"
    assert body["event_count"] == 6
    assert body["size_bytes"] > 0

    stored_text = created.text
    assert "supersecret" not in stored_text
    assert "tok123" not in stored_text
    assert "MySecretPass!" not in stored_text
    assert "leak" not in stored_text
    assert "leaked_tok_12345" not in stored_text
    assert "frag-secret" not in stored_text
    assert "oauth-code" not in stored_text
    assert "Alder Ridge Labs" in stored_text
    assert body["recording"]["events"][0]["url"] == "https://example.test/login?page=1#Account/view/7"
    assert body["recording"]["events"][1].get("value") is None
    assert body["recording"]["events"][4]["kind"] == "observe"
    assert body["recording"]["events"][4]["value"] == "Alder Ridge Labs"
    assert body["recording"]["events"][5].get("value") is None

    listed = client.get("/v1/recordings/raw", headers=_headers("p1", "test-api-key-000001"))
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    fetched = client.get(f"/v1/recordings/raw/{body['id']}", headers=_headers("p1", "test-api-key-000001"))
    assert fetched.status_code == 200
    assert fetched.json()["id"] == body["id"]

    # Cross-project isolation
    assert client.get("/v1/recordings/raw", headers=_headers("p2", "test-api-key-000002")).json()["items"] == []
    assert client.get(f"/v1/recordings/raw/{body['id']}", headers=_headers("p2", "test-api-key-000002")).status_code == 404

    # Size limit
    oversized = {
        "version": "1",
        "id": "huge",
        "events": [
            {
                "kind": "fill",
                "url": "https://example.test/form",
                "timestamp": 1.0,
                "selectors": [{"kind": "css", "value": "#f"}],
                "value": "a" * 90_000,
            }
            for _ in range(13)
        ],
    }
    too_big = client.post(
        "/v1/recordings/raw",
        headers=_headers("p1", "test-api-key-000001"),
        json={"recording": oversized},
    )
    assert too_big.status_code == 413
    assert too_big.json()["detail"]["code"] == "recording_too_large"
    db.close()


def test_compile_raw_recording_returns_draft_and_fails_closed_without_fake_fallback(monkeypatch):
    store, db = _make_store()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    # 1. Missing API key returns 503 with no fake fallback.
    client_no_key = TestClient(create_app(store))
    raw_id = client_no_key.post(
        "/v1/recordings/raw",
        headers=_headers("p1", "test-api-key-000001"),
        json={"recording": _raw_recording()},
    ).json()["id"]

    missing_key_resp = client_no_key.post(f"/v1/recordings/{raw_id}/compile", headers=_headers("p1", "test-api-key-000001"))
    assert missing_key_resp.status_code == 503
    assert missing_key_resp.json()["detail"]["code"] == "compiler_unconfigured"

    # 2. Provider failure returns 502 with no fake fallback.
    class FailingProvider:
        model = "fake-failing"

        async def complete(self, prompt: str):
            raise RuntimeError("upstream gateway timeout")

    failing_client = TestClient(create_app(store, compiler_provider=FailingProvider()))
    failed_resp = failing_client.post(f"/v1/recordings/{raw_id}/compile", headers=_headers("p1", "test-api-key-000001"))
    assert failed_resp.status_code == 502
    assert failed_resp.json()["detail"]["code"] == "compiler_failed"

    # 3. A workflow targeting an origin absent from the recording is refused.
    class HijackedProvider:
        model = "fake-hijacked"

        async def complete(self, prompt: str):
            return {"workflow": _workflow("hijacked", risk="write"), "decisions": [], "warnings": []}

    hijacked_client = TestClient(create_app(store, compiler_provider=HijackedProvider()))
    hijacked = hijacked_client.post(f"/v1/recordings/{raw_id}/compile", headers=_headers("p1", "test-api-key-000001"))
    assert hijacked.status_code == 502
    assert hijacked.json()["detail"]["code"] == "compiler_failed"

    # 4. Valid provider returns validated draft with parameters & usage, without auto-saving.
    compiled_workflow = _workflow("compiled-demo", risk="write")
    compiled_workflow["actions"][0]["url"] = "https://example.test/form"
    compiled_workflow["actions"][1]["selectors"] = [{"kind": "label", "value": "Customer"}]
    compiled_workflow["actions"][1]["evidence"] = ["event 3"]

    class ValidProvider:
        model = "gpt-4o-mini"

        async def complete(self, prompt: str):
            assert "UNTRUSTED_CAPTURE_JSON:" in prompt
            return {
                "workflow": compiled_workflow,
                "decisions": [{"action_id": "fill_customer", "explanation": "Parameterized customer name", "evidence": ["event 2"]}],
                "warnings": ["Verify target origin before write execution"],
                "_usage": {"prompt_tokens": 110, "completion_tokens": 55, "total_tokens": 165},
            }

    valid_client = TestClient(create_app(store, compiler_provider=ValidProvider()))
    compiled = valid_client.post(f"/v1/recordings/{raw_id}/compile", headers=_headers("p1", "test-api-key-000001"), json={})
    assert compiled.status_code == 200
    payload = compiled.json()
    assert payload["status"] == "draft"
    assert payload["recording_id"] == raw_id
    assert payload["definition"]["id"] == "compiled-demo"
    assert "customer_name" in payload["parameters"]
    assert payload["usage"]["total_tokens"] == 165
    assert payload["decisions"][0]["action_id"] == "fill_customer"
    # Compiling alone must not persist a saved workflow version.
    assert valid_client.get("/v1/workflows", headers=_headers("p1", "test-api-key-000001")).json()["items"] == []
    # Cross-project compile must return 404.
    assert valid_client.post(f"/v1/recordings/{raw_id}/compile", headers=_headers("p2", "test-api-key-000002")).status_code == 404
    db.close()


def test_save_version_ingests_knowledge_and_surfaces_failures_without_corrupting_save(monkeypatch):
    store, db = _make_store()
    monkeypatch.delenv("WORKFLOWCAPTURE_NEO4J_URL", raising=False)
    monkeypatch.delenv("WORKFLOWCAPTURE_QDRANT_URL", raising=False)
    monkeypatch.delenv("WC_NEO4J_PASSWORD", raising=False)
    monkeypatch.delenv("WC_QDRANT_KEY", raising=False)

    # Unconfigured knowledge skips ingestion cleanly.
    plain_client = TestClient(create_app(store))
    skipped = plain_client.post("/v1/recordings", headers=_headers("p1", "test-api-key-000001"), json={"workflow": _workflow("wf-1")})
    assert skipped.status_code == 201
    assert skipped.json()["knowledge"]["status"] == "skipped"

    # Configured knowledge indexes on save.
    class HealthyRetrieval:
        def __init__(self):
            self.learned = []

        def learn(self, project, workflow, explanations=None):
            self.learned.append((project, workflow.id, explanations))
            return "rev-abc-123"

        def retrieve(self, project, query, *, limit=5, origin=None):
            return {
                "vector_baseline": [{"id": "pt-1", "score": 0.9, "payload": {"key": "rev-abc-123:fill_customer", "project": project}}],
                "evidence": [
                    {
                        "key": "rev-abc-123:fill_customer",
                        "action": "fill_customer",
                        "description": "Demo fill_customer fill Name",
                        "origin": "http://127.0.0.1:18681",
                        "project": project,
                        "depth": 0,
                        "score": 0.925,
                        "vector_score": 0.9,
                        "seed_keys": ["rev-abc-123:fill_customer"],
                        "prerequisites": ["go"],
                        "references": ["event 2"],
                        "selectors": [{"kind": "label", "value": "Name", "role": None}],
                    }
                ],
            }

    retrieval = HealthyRetrieval()
    indexed_client = TestClient(create_app(store, knowledge_service=retrieval))
    saved_v2 = indexed_client.post(
        "/v1/workflows/wf-1/versions",
        headers=_headers("p1", "test-api-key-000001"),
        json={"workflow": _workflow("wf-1", "Demo v2"), "explanations": {"fill_customer": "Fill customer name"}},
    )
    assert saved_v2.status_code == 201
    assert saved_v2.json()["version"] == 2
    assert saved_v2.json()["knowledge"] == {"status": "indexed", "revision": "rev-abc-123", "error": None}
    assert retrieval.learned[0][0] == "p1"

    # Versions endpoint lists v1 and v2; cross-project returns 404.
    versions = indexed_client.get("/v1/workflows/wf-1/versions", headers=_headers("p1", "test-api-key-000001"))
    assert versions.status_code == 200
    assert [v["version"] for v in versions.json()["items"]] == [1, 2]
    assert indexed_client.get("/v1/workflows/wf-1/versions", headers=_headers("p2", "test-api-key-000002")).status_code == 404

    # Search returns provenance.
    search = indexed_client.get("/v1/capabilities/search", headers=_headers("p1", "test-api-key-000001"), params={"q": "customer name"})
    assert search.status_code == 200
    item = search.json()["items"][0]
    assert item["provenance"]["prerequisites"] == ["go"]
    assert item["provenance"]["references"] == ["event 2"]
    assert item["provenance"]["selectors"][0]["value"] == "Name"

    # Failing knowledge ingestion must not corrupt the saved workflow version.
    class FailingRetrieval:
        def learn(self, project, workflow, explanations=None):
            raise RuntimeError("Neo4j connection refused")

        def retrieve(self, project, query, *, limit=5, origin=None):
            raise RuntimeError("Qdrant connection refused")

    failing_client = TestClient(create_app(store, knowledge_service=FailingRetrieval()))
    saved_v3 = failing_client.post("/v1/recordings", headers=_headers("p1", "test-api-key-000001"), json={"workflow": _workflow("wf-1", "Demo v3")})
    assert saved_v3.status_code == 201
    assert saved_v3.json()["version"] == 3
    assert saved_v3.json()["knowledge"]["status"] == "failed"
    assert "Neo4j connection refused" in saved_v3.json()["knowledge"]["error"]
    assert failing_client.get("/v1/workflows/wf-1/versions/3", headers=_headers("p1", "test-api-key-000001")).status_code == 200
    assert failing_client.get("/v1/capabilities/search", headers=_headers("p1", "test-api-key-000001"), params={"q": "customer"}).status_code == 502
    db.close()


def test_capability_search_rejects_unconfigured_blank_and_cross_project_evidence(monkeypatch):
    store, db = _make_store()
    monkeypatch.delenv("WORKFLOWCAPTURE_NEO4J_URL", raising=False)
    monkeypatch.delenv("WORKFLOWCAPTURE_QDRANT_URL", raising=False)
    monkeypatch.delenv("WC_NEO4J_PASSWORD", raising=False)
    monkeypatch.delenv("WC_QDRANT_KEY", raising=False)

    unconfigured = TestClient(create_app(store))
    assert unconfigured.get("/v1/capabilities/search", headers=_headers("p1", "test-api-key-000001"), params={"q": "demo"}).status_code == 503
    assert unconfigured.get("/v1/capabilities/search", headers=_headers("p1", "test-api-key-000001"), params={"q": "   "}).status_code == 422

    class LeakyRetrieval:
        def retrieve(self, project, query, *, limit=5, origin=None):
            return {"evidence": [{"key": "x", "project": "other-project"}], "vector_baseline": []}

    leaky_client = TestClient(create_app(store, knowledge_service=LeakyRetrieval()))
    assert leaky_client.get("/v1/capabilities/search", headers=_headers("p1", "test-api-key-000001"), params={"q": "demo"}).status_code == 502
    db.close()


def test_executions_list_filter_events_and_openapi_completeness():
    store, db = _make_store()
    client = TestClient(create_app(store))
    assert client.post("/v1/recordings", headers=_headers("p1", "test-api-key-000001"), json={"workflow": _workflow("wf-a")}).status_code == 201
    assert client.post("/v1/recordings", headers=_headers("p1", "test-api-key-000001"), json={"workflow": _workflow("wf-b")}).status_code == 201

    e1 = client.post(
        "/v1/workflows/wf-a/versions/1/executions",
        headers=_headers("p1", "test-api-key-000001"),
        json={"inputs": {"customer_name": "Alpha"}},
    ).json()
    e2 = client.post(
        "/v1/workflows/wf-b/versions/1/executions",
        headers=_headers("p1", "test-api-key-000001"),
        json={"inputs": {"customer_name": "Beta"}},
    ).json()
    store.append_execution_event("p1", e1["id"], "recovery", "proposed", action_id="fill_customer", detail={"rationale": "test"})

    all_execs = client.get("/v1/executions", headers=_headers("p1", "test-api-key-000001"))
    assert all_execs.status_code == 200
    assert len(all_execs.json()["items"]) == 2

    filtered = client.get("/v1/executions", headers=_headers("p1", "test-api-key-000001"), params={"workflow_id": "wf-a", "status": "queued"})
    assert filtered.status_code == 200
    assert [item["id"] for item in filtered.json()["items"]] == [e1["id"]]
    assert [ev["event_type"] for ev in filtered.json()["items"][0]["events"]] == ["execution", "recovery"]

    events_resp = client.get(f"/v1/executions/{e1['id']}/events", headers=_headers("p1", "test-api-key-000001"))
    assert events_resp.status_code == 200
    assert events_resp.json()["items"][1]["status"] == "proposed"

    # Cross-project isolation
    assert client.get("/v1/executions", headers=_headers("p2", "test-api-key-000002")).json()["items"] == []
    assert client.get(f"/v1/executions/{e2['id']}", headers=_headers("p2", "test-api-key-000002")).status_code == 404
    assert client.get(f"/v1/executions/{e2['id']}/events", headers=_headers("p2", "test-api-key-000002")).status_code == 404

    openapi = client.get("/openapi.json").json()
    for path in (
        "/v1/recordings/raw",
        "/v1/recordings/raw/{recording_id}",
        "/v1/recordings/{recording_id}/compile",
        "/v1/workflows/{workflow_id}/versions",
        "/v1/capabilities/search",
        "/v1/executions",
        "/v1/executions/{execution_id}/events",
    ):
        assert path in openapi["paths"]
    for schema_name in (
        "RawRecordingCreate",
        "RawRecordingResponse",
        "CompileResponse",
        "WorkflowSaveResponse",
        "CapabilitySearchResponse",
        "ExecutionResponse",
        "ExecutionListResponse",
    ):
        assert schema_name in openapi["components"]["schemas"]
    db.close()
