import tempfile

from fastapi.testclient import TestClient

from workflowcapture.api.app import create_app
from workflowcapture.api.store import Store


def workflow(name="Demo"):
    return {"version": "1", "id": "demo", "name": name, "objective": "test", "actions": [{"id": "go", "kind": "navigate", "url": "https://example.test", "side_effect": False}], "risk": "read", "review_required": False}

def write_workflow():
    item = workflow("Write")
    item["risk"] = "write"
    item["review_required"] = True
    return item


def client():
    db = tempfile.NamedTemporaryFile(suffix=".db")
    store = Store("sqlite:///" + db.name)
    store.add_project("p1", "Project", "secret-key-00001")
    return TestClient(create_app(store)), db


def auth(client):
    return {"X-Project-ID": "p1", "Authorization": "Bearer secret-key-00001"}


def test_ready_openapi_and_authentication():
    c, db = client()
    assert c.get("/ready").json() == {"status": "ready"}
    assert "/v1/recordings" in c.get("/openapi.json").json()["paths"]
    assert c.get("/v1/workflows").status_code == 401
    assert c.get("/v1/workflows", headers=auth(c)).status_code == 200
    db.close()


def test_record_versions_queue_and_audit():
    c, db = client()
    headers = auth(c)
    first = c.post("/v1/recordings", headers=headers, json={"workflow": workflow()})
    second = c.post("/v1/recordings", headers=headers, json={"workflow": workflow("Second")})
    assert first.status_code == second.status_code == 201
    assert (first.json()["version"], second.json()["version"]) == (1, 2)
    assert c.post("/v1/workflows/demo/versions/2/executions", headers=headers, json={"timeout_seconds": 301}).status_code == 422
    job = c.post("/v1/workflows/demo/versions/2/executions", headers=headers, json={"inputs": {}, "timeout_seconds": 42})
    assert job.status_code == 202 and job.json()["status"] == "queued"
    assert job.json()["timeout_seconds"] == 42
    assert c.get("/v1/executions/" + job.json()["id"], headers=headers).json()["status"] == "queued"
    assert c.get("/v1/audit-events", headers=headers).json()["items"]
    db.close()


def test_write_execution_requires_approval():
    c, db = client()
    headers = auth(c)
    assert c.post("/v1/recordings", headers=headers, json={"workflow": write_workflow()}).status_code == 201

    rejected = c.post("/v1/workflows/demo/versions/1/executions", headers=headers, json={})
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "approval_required"

    approved = c.post("/v1/workflows/demo/versions/1/executions", headers=headers, json={"approved": True})
    assert approved.status_code == 202
    assert approved.json()["status"] == "queued"
    db.close()


def test_invalid_workflow_and_project_boundary():
    c, db = client()
    assert c.post("/v1/recordings", headers=auth(c), json={"workflow": {"id": "bad"}}).status_code == 422
    other = {"X-Project-ID": "other", "Authorization": "Bearer secret-key-00001"}
    assert c.get("/v1/workflows", headers=other).status_code == 403
    db.close()
