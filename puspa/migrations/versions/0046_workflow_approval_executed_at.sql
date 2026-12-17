-- Consume a granted workflow approval exactly once before execution.
-- Reversible: yes; down drops the consumption marker.
-- migrate:up
ALTER TABLE workflow_approvals ADD COLUMN IF NOT EXISTS executed_at TIMESTAMPTZ;

-- migrate:down
ALTER TABLE workflow_approvals DROP COLUMN IF EXISTS executed_at;
