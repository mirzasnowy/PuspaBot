-- Live workflow executor: resumable run state, idempotency, effect
-- receipts, in-app notifications, and payment drafts (draft only,
-- never a payment). Reversible: yes; down drops the new tables/columns.
-- migrate:up
ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS state JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS caller_key TEXT;

CREATE TABLE IF NOT EXISTS workflow_effects (
    idempotency_key TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL,
    run_id UUID,
    block TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'claimed',
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT workflow_effect_status_check
        CHECK (status IN ('claimed', 'completed', 'failed'))
);

CREATE TABLE IF NOT EXISTS workflow_notifications (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL,
    run_id UUID,
    message TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'in_app',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workflow_payment_drafts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL,
    run_id UUID,
    provider TEXT NOT NULL,
    amount BIGINT NOT NULL,
    purpose TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft_created',
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT workflow_payment_draft_status_check
        CHECK (status IN ('draft_created', 'expired', 'cancelled'))
);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_caller_key
    ON workflow_runs(workflow_id, user_id, caller_key);
CREATE INDEX IF NOT EXISTS idx_workflow_notifications_user
    ON workflow_notifications(user_id, created_at DESC);

-- migrate:down
DROP INDEX IF EXISTS idx_workflow_notifications_user;
DROP INDEX IF EXISTS idx_workflow_runs_caller_key;
DROP TABLE IF EXISTS workflow_payment_drafts;
DROP TABLE IF EXISTS workflow_notifications;
DROP TABLE IF EXISTS workflow_effects;
ALTER TABLE workflow_runs DROP COLUMN IF EXISTS caller_key;
ALTER TABLE workflow_runs DROP COLUMN IF EXISTS state;
