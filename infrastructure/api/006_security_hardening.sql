-- Harden API key storage, per-project origin allowlists, execution approvals, and durable replay state.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS api_key_hash TEXT;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS allowed_origins JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS allow_private_origins BOOLEAN NOT NULL DEFAULT FALSE;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'projects' AND column_name = 'api_key'
    ) THEN
        UPDATE projects
        SET api_key_hash = 'sha256$' || encode(sha256(convert_to(api_key, 'UTF8')), 'hex')
        WHERE api_key_hash IS NULL AND api_key IS NOT NULL;
        ALTER TABLE projects DROP COLUMN api_key;
    END IF;
END $$;

ALTER TABLE projects ALTER COLUMN api_key_hash SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS projects_api_key_hash_idx ON projects(api_key_hash);

ALTER TABLE executions ADD COLUMN IF NOT EXISTS approved_by TEXT;
ALTER TABLE executions ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS execution_replay_state (
    execution_id UUID NOT NULL REFERENCES executions(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id),
    action_id TEXT NOT NULL,
    side_effect BOOLEAN NOT NULL DEFAULT FALSE,
    state TEXT NOT NULL CHECK (state IN ('completed', 'unresolved', 'verified_not_applied', 'verified_applied')),
    updated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (execution_id, action_id)
);
CREATE INDEX IF NOT EXISTS execution_replay_state_project_exec_idx
    ON execution_replay_state(project_id, execution_id);
