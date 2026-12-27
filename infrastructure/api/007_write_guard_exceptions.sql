-- Add per-project narrow write-guard endpoint exception list for unapproved read-only/login runs.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS write_guard_exceptions JSONB NOT NULL DEFAULT '[]'::jsonb;
