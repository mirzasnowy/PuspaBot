-- Bind a user to the stable Google subject (sub) at first login.
-- migrate:up
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_unique
    ON users (google_sub) WHERE google_sub IS NOT NULL;

-- migrate:down
DROP INDEX IF EXISTS users_google_sub_unique;
ALTER TABLE users DROP COLUMN IF EXISTS google_sub;
