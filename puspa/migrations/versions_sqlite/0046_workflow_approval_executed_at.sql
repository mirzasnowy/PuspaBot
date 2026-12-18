-- Generated from puspa/migrations/versions/0046_workflow_approval_executed_at.sql.
-- migrate:up
ALTER TABLE workflow_approvals ADD COLUMN executed_at TIMESTAMPTZ;

-- migrate:down
ALTER TABLE workflow_approvals DROP COLUMN executed_at;
