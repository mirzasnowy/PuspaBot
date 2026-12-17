-- Generated from puspa/migrations/versions/0048_google_sub.sql.
-- migrate:up
ALTER TABLE users ADD COLUMN google_sub TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_unique
    ON users (google_sub) WHERE google_sub IS NOT NULL;

-- migrate:down
DROP INDEX IF EXISTS users_google_sub_unique;
ALTER TABLE users DROP COLUMN google_sub;
