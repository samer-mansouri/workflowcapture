import os
import threading
import uuid

import pytest

from workflowcapture.api.postgres import PostgresStore


pytestmark = pytest.mark.skipif(
    not os.getenv("WORKFLOWCAPTURE_TEST_POSTGRES_URL"),
    reason="WORKFLOWCAPTURE_TEST_POSTGRES_URL is required",
)


def _store(url):
    return PostgresStore(url)


def test_postgres_store_migrates_idempotently_and_persists_json():
    url = os.environ["WORKFLOWCAPTURE_TEST_POSTGRES_URL"]
    project_id = f"project-{uuid.uuid4()}"
    api_key = f"key-{uuid.uuid4()}"
    first = _store(url)
    first.add_project(project_id, "Project", api_key)
    workflow = first.create_workflow(project_id, "workflow", {"steps": ["one"]})
    execution = first.execution(project_id, "workflow", workflow["version"], {"input": 1}, 42)
    first.audit(project_id, "actor", "created", "workflow", "workflow", {"version": 1})
    first.close()

    second = _store(url)
    assert second.get_workflow(project_id, "workflow", 1)["definition"] == {"steps": ["one"]}
    assert second.get_execution(project_id, execution["id"])["inputs"] == {"input": 1}
    assert second.get_execution(project_id, execution["id"])["events"][0]["status"] == "queued"
    assert second.audit_events(project_id, 10)[0]["detail"] == {"version": 1}
    assert second._execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 5

    raw = second.create_raw_recording(project_id, "rec-pg", "1", "PG Rec", 1, 120, {"version": "1", "id": "rec-pg", "events": []})
    assert second.get_raw_recording(project_id, raw["id"])["recording_id"] == "rec-pg"
    assert second.get_raw_recording("other-project", raw["id"]) is None
    assert len(second.list_workflow_versions(project_id, "workflow")) == 1
    assert len(second.list_executions(project_id, workflow_id="workflow", status="queued")) == 1
    second.close()


def test_postgres_version_allocation_is_transactional_under_concurrency():
    url = os.environ["WORKFLOWCAPTURE_TEST_POSTGRES_URL"]
    project_id = f"project-{uuid.uuid4()}"
    api_key = f"key-{uuid.uuid4()}"
    seed = _store(url)
    seed.add_project(project_id, "Project", api_key)
    seed.close()

    barrier = threading.Barrier(2)
    versions = []
    errors = []

    def create():
        store = None
        try:
            store = _store(url)
            barrier.wait()
            versions.append(store.create_workflow(project_id, "workflow", {"thread": str(uuid.uuid4())})["version"])
        except Exception as exc:  # pragma: no cover - assertion reports the actual driver error
            errors.append(exc)
        finally:
            if store:
                store.close()

    threads = [threading.Thread(target=create) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    assert sorted(versions) == [1, 2]
