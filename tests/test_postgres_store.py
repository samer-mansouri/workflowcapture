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
    first = _store(url)
    first.add_project("project", "Project", "key")
    workflow = first.create_workflow("project", "workflow", {"steps": ["one"]})
    execution = first.execution("project", "workflow", workflow["version"], {"input": 1}, 42)
    first.audit("project", "actor", "created", "workflow", "workflow", {"version": 1})
    first.close()

    second = _store(url)
    assert second.get_workflow("project", "workflow", 1)["definition"] == {"steps": ["one"]}
    assert second.get_execution("project", execution["id"])["inputs"] == {"input": 1}
    assert second.audit_events("project", 10)[0]["detail"] == {"version": 1}
    assert second._execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 2
    second.close()


def test_postgres_version_allocation_is_transactional_under_concurrency():
    url = os.environ["WORKFLOWCAPTURE_TEST_POSTGRES_URL"]
    seed = _store(url)
    seed.add_project("project", "Project", "key")
    seed.close()

    barrier = threading.Barrier(2)
    versions = []
    errors = []

    def create():
        store = None
        try:
            store = _store(url)
            barrier.wait()
            versions.append(store.create_workflow("project", "workflow", {"thread": str(uuid.uuid4())})["version"])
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
