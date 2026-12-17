-- Explicit custom-model wire format and safe auth-header choice.
-- migrate:up
ALTER TABLE model_settings ADD COLUMN IF NOT EXISTS api_format TEXT NOT NULL DEFAULT 'openai_chat';
ALTER TABLE model_settings ADD COLUMN IF NOT EXISTS auth_header TEXT;
ALTER TABLE model_settings ADD COLUMN IF NOT EXISTS auth_scheme TEXT;

-- migrate:down
ALTER TABLE model_settings DROP COLUMN IF EXISTS auth_scheme;
ALTER TABLE model_settings DROP COLUMN IF EXISTS auth_header;
ALTER TABLE model_settings DROP COLUMN IF EXISTS api_format;
