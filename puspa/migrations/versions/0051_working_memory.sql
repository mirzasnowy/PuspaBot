-- Durable working memory (ChatGPT memory Part 1-2).
--
-- Working memory used to live only in RAM (`puspa/memory/working.py`):
-- a restart forgot everything the brain was holding. This table is
-- the durable home of the same bounded store, one row per held item,
-- keyed by (user_id, agent_id, key). Decay, rehearsal and promotion
-- keep their in-memory rules; this table only makes the slots
-- survive a restart (`puspa/memory/persistent_working.py`).
--
-- `user_id` is plain TEXT, not a foreign key, like
-- `turn_commit_retries` (0030): memory is keyed by the same opaque
-- string user ids the rest of the memory layer uses. Ownership is
-- enforced the same way as the other memory tables: row level
-- security with the `app.current_user_id` setting, plus a grant to
-- the `puspa_app` role when that role exists.
--
-- Reversible: yes. The down section drops the policy and the table
-- (and their data, so roll back on a data copy first, never on a
-- live database without a backup).
--
-- Apply with: python -m puspa.migrations up
-- Never edit an applied migration: add a new numbered migration instead.
-- Never run this file with psql -f: only the migration runner applies
-- it, in order, inside one transaction per migration.

-- migrate:up
CREATE TABLE IF NOT EXISTS working_memory_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT 'puspa',
    key TEXT NOT NULL,
    content TEXT NOT NULL,
    attention DOUBLE PRECISION NOT NULL DEFAULT 0.5
        CHECK (attention >= 0 AND attention <= 1),
    rehearsals INT NOT NULL DEFAULT 0,
    promoted BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_touched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, agent_id, key)
);
CREATE INDEX IF NOT EXISTS idx_working_memory_user
    ON working_memory_items(user_id, agent_id, last_touched_at DESC);

ALTER TABLE working_memory_items ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'puspa_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE
            ON working_memory_items TO puspa_app;
    END IF;
END $$;

DROP POLICY IF EXISTS isolasi_working_memory_items
    ON working_memory_items;
CREATE POLICY isolasi_working_memory_items ON working_memory_items
    USING (current_setting('app.current_user_id', true) = user_id)
    WITH CHECK (current_setting('app.current_user_id', true) = user_id);

-- migrate:down
DROP POLICY IF EXISTS isolasi_working_memory_items
    ON working_memory_items;
DROP TABLE IF EXISTS working_memory_items;
