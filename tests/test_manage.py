from __future__ import annotations

import os
import uuid

import pytest

from workflowcapture.api import manage
from workflowcapture.api.postgres import PostgresStore
from workflowcapture.api.store import Store

KEY = "manage-test-key-0001"


@pytest.fixture(params=["sqlite", "postgres"])
def store(request, tmp_path, monkeypatch):
    if request.param == "postgres":
        url = os.getenv("WORKFLOWCAPTURE_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("WORKFLOWCAPTURE_TEST_POSTGRES_URL is required")
        opened = PostgresStore(url)
    else:
        url = f"sqlite:///{tmp_path / 'manage.db'}"
        opened = Store(url)
    monkeypatch.setenv("WORKFLOWCAPTURE_DATABASE_URL", url)
    monkeypatch.delenv("WORKFLOWCAPTURE_PROJECT_KEY", raising=False)
    yield opened
    opened._conn.close()


@pytest.fixture
def project_id():
    return f"manage-{uuid.uuid4()}"


def test_generated_key_authenticates_and_is_shown_once(store, project_id, capsys):
    assert manage.main(["create-project", project_id, "--name", "Demo"]) == 0
    key = capsys.readouterr().out.strip().splitlines()[1].removeprefix("API key (shown once): ")
    assert store.project(project_id, key)

    assert manage.main(["list-projects"]) == 0
    listed = capsys.readouterr().out
    assert f"{project_id}\tDemo\t-\tpublic" in listed
    assert key not in listed


def test_supplied_key_is_used_but_never_printed(store, project_id, capsys, monkeypatch):
    monkeypatch.setenv("WORKFLOWCAPTURE_PROJECT_KEY", KEY)
    assert manage.main(["create-project", project_id, "--origin", "https://app.example.com"]) == 0
    assert KEY not in capsys.readouterr().out
    assert store.project(project_id, KEY)
    assert store.get_project_origins(project_id) == ({"https://app.example.com"}, False)


def test_set_origins_replaces_the_list_and_guards_private_hosts(store, project_id, capsys):
    manage.main(["create-project", project_id, "--origin", "https://old.example.com"])
    private = "http://127.0.0.1:18681"
    assert manage.main(["set-origins", project_id, private]) == 1
    assert store.get_project_origins(project_id) == ({"https://old.example.com"}, False)
    store._conn.commit()

    assert manage.main(["set-origins", project_id, private, "--allow-private-origins"]) == 0
    assert store.get_project_origins(project_id) == ({private}, True)
    capsys.readouterr()
    manage.main(["list-projects"])
    assert f"{project_id}\t{project_id}\t{private}\tprivate" in capsys.readouterr().out


def test_mistakes_exit_with_a_message(store, project_id, capsys, monkeypatch):
    assert manage.main(["create-project", project_id]) == 0
    assert manage.main(["create-project", project_id]) == 1
    assert "project already exists" in capsys.readouterr().err
    assert manage.main(["set-origins", "missing-project", "https://app.example.com"]) == 1
    assert "unknown project" in capsys.readouterr().err
    monkeypatch.setenv("WORKFLOWCAPTURE_PROJECT_KEY", "short")
    assert manage.main(["create-project", f"{project_id}-2"]) == 1
    assert "at least 16 characters" in capsys.readouterr().err


def test_database_url_is_required(capsys, monkeypatch):
    monkeypatch.delenv("WORKFLOWCAPTURE_DATABASE_URL", raising=False)
    assert manage.main(["list-projects"]) == 1
    assert "WORKFLOWCAPTURE_DATABASE_URL" in capsys.readouterr().err
