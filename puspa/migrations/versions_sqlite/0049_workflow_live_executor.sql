-- Generated from puspa/migrations/versions/0048_workflow_live_executor.sql by
-- scripts/generate_sqlite_migrations.py. Do not edit by hand;
-- edit the Postgres file and regenerate.

-- migrate:up
ALTER TABLE workflow_runs ADD COLUMN state JSONB NOT NULL DEFAULT '{}';

ALTER TABLE workflow_runs ADD COLUMN caller_key TEXT;

CREATE TABLE IF NOT EXISTS workflow_effects (
    idempotency_key TEXT PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL,
    run_id UUID,
    block TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'claimed',
    result JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now')),
    CONSTRAINT workflow_effect_status_check
        CHECK (status IN ('claimed', 'completed', 'failed'))
);

CREATE TABLE IF NOT EXISTS workflow_notifications (
    id UUID PRIMARY KEY DEFAULT (lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4' || substr(lower(hex(randomblob(2))), 2) || '-' || substr('ab89', 1 + (abs(random()) % 4), 1) || substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)))),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL,
    run_id UUID,
    message TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'in_app',
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))
);

CREATE TABLE IF NOT EXISTS workflow_payment_drafts (
    id UUID PRIMARY KEY DEFAULT (lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4' || substr(lower(hex(randomblob(2))), 2) || '-' || substr('ab89', 1 + (abs(random()) % 4), 1) || substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)))),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow_id UUID NOT NULL,
    run_id UUID,
    provider TEXT NOT NULL,
    amount BIGINT NOT NULL,
    purpose TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft_created',
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now')),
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

ALTER TABLE workflow_runs DROP COLUMN caller_key;

ALTER TABLE workflow_runs DROP COLUMN state;
