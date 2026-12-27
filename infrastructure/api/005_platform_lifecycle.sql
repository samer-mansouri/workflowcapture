-- Raw recordings and persisted execution/recovery events for full workflow lifecycle.
CREATE TABLE IF NOT EXISTS raw_recordings (
    id UUID PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    recording_id TEXT NOT NULL,
    version TEXT NOT NULL,
    name TEXT,
    event_count INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL,
    recording JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS raw_recordings_project_created_idx ON raw_recordings(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS execution_events (
    id UUID PRIMARY KEY,
    execution_id UUID NOT NULL REFERENCES executions(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id),
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    action_id TEXT,
    kind TEXT,
    status TEXT NOT NULL,
    error TEXT,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE(execution_id, seq)
);
CREATE INDEX IF NOT EXISTS execution_events_project_exec_seq_idx ON execution_events(project_id, execution_id, seq ASC);
