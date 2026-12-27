-- Durable execution ownership. A running job is never requeued after a worker restart.
ALTER TABLE executions ADD COLUMN IF NOT EXISTS worker_id TEXT;
ALTER TABLE executions ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;
ALTER TABLE executions ADD COLUMN IF NOT EXISTS approved BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS executions_queue_idx ON executions(status, created_at);
