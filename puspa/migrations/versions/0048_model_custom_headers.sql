-- Custom non-auth header NAMES only; values live in the vault
-- (byok-headers:<provider>), never in this table.
-- migrate:up
ALTER TABLE model_settings ADD COLUMN IF NOT EXISTS custom_header_names TEXT;

-- migrate:down
ALTER TABLE model_settings DROP COLUMN IF EXISTS custom_header_names;
