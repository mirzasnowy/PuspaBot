-- Generated from puspa/migrations/versions/0051_working_memory.sql by
-- scripts/generate_sqlite_migrations.py. Do not edit by hand;
-- edit the Postgres file and regenerate.

-- migrate:up
CREATE TABLE IF NOT EXISTS working_memory_items (
    id UUID PRIMARY KEY DEFAULT (lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4' || substr(lower(hex(randomblob(2))), 2) || '-' || substr('ab89', 1 + (abs(random()) % 4), 1) || substr(lower(hex(randomblob(2))), 2) || '-' || lower(hex(randomblob(6)))),
    user_id TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT 'puspa',
    key TEXT NOT NULL,
    content TEXT NOT NULL,
    attention DOUBLE PRECISION NOT NULL DEFAULT 0.5
        CHECK (attention >= 0 AND attention <= 1),
    rehearsals INT NOT NULL DEFAULT 0,
    promoted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now')),
    last_touched_at TIMESTAMPTZ NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00','now')),
    UNIQUE (user_id, agent_id, key)
);

CREATE INDEX IF NOT EXISTS idx_working_memory_user
    ON working_memory_items(user_id, agent_id, last_touched_at DESC);

-- migrate:down
DROP TABLE IF EXISTS working_memory_items;
