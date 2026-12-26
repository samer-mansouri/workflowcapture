-- Add execution timeouts to databases created before 001_api.sql included the column.
ALTER TABLE executions
    ADD COLUMN IF NOT EXISTS timeout_seconds INTEGER NOT NULL DEFAULT 300
    CHECK (timeout_seconds BETWEEN 1 AND 300);
