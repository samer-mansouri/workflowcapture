import sqlite3

from workflowcapture.api.store import Store


_OLD_SCHEMA = """
CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, api_key TEXT NOT NULL UNIQUE);
CREATE TABLE workflows (id TEXT NOT NULL, project_id TEXT NOT NULL, version INTEGER NOT NULL, definition TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(project_id,id,version));
CREATE TABLE executions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, workflow_id TEXT NOT NULL, workflow_version INTEGER NOT NULL, status TEXT NOT NULL, inputs TEXT NOT NULL, outputs TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE audit_events (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT, detail TEXT NOT NULL, created_at TEXT NOT NULL);
"""


def test_old_sqlite_schema_is_migrated_and_existing_execution_gets_default(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(_OLD_SCHEMA)
    connection.execute(
        "INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("run-1", "project", "workflow", 1, "queued", "{}", "{}", None, "created", None),
    )
    connection.commit()
    connection.close()

    store = Store(f"sqlite:///{path}")
    assert store.get_execution("project", "run-1")["timeout_seconds"] == 300
    store.execution("project", "workflow", 1, {}, timeout_seconds=42)
    store._conn.close()

    reopened = Store(f"sqlite:///{path}")
    assert reopened.get_execution("project", "run-1")["timeout_seconds"] == 300
    assert reopened._execute("SELECT COUNT(*) FROM pragma_table_info('executions') WHERE name='timeout_seconds'").fetchone()[0] == 1
    assert reopened.list_raw_recordings("project") == []
    assert reopened.list_execution_events("project", "run-1") == []
    reopened._conn.close()


def test_new_sqlite_schema_migration_is_idempotent(tmp_path):
    path = tmp_path / "new.db"
    first = Store(f"sqlite:///{path}")
    first._conn.close()

    second = Store(f"sqlite:///{path}")
    item = second.execution("project", "workflow", 1, {}, timeout_seconds=17)
    assert item["timeout_seconds"] == 17
    assert second.get_execution("project", item["id"])["timeout_seconds"] == 17
    second._conn.close()
