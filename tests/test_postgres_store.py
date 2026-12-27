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
    assert second.audit_events(project_id, 10)[0]["detail"] == {"version": 1}
    assert second._execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 3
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
