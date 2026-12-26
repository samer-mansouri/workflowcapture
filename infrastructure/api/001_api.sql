-- WorkflowCapture PostgreSQL schema (apply with psql or the deployment migration runner).
CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, api_key TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS workflows (id TEXT NOT NULL, project_id TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL, definition JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL, PRIMARY KEY(project_id, id, version));
CREATE TABLE IF NOT EXISTS executions (id UUID PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), workflow_id TEXT NOT NULL, workflow_version INTEGER NOT NULL, status TEXT NOT NULL, inputs JSONB NOT NULL, outputs JSONB NOT NULL, error TEXT, timeout_seconds INTEGER NOT NULL CHECK (timeout_seconds BETWEEN 1 AND 300), created_at TIMESTAMPTZ NOT NULL, finished_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS audit_events (id UUID PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), actor TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT NOT NULL, resource_id TEXT, detail JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL);
CREATE INDEX IF NOT EXISTS audit_events_project_created_idx ON audit_events(project_id, created_at DESC);
