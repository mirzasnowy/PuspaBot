-- Generated from puspa/migrations/versions/0047_model_api_format.sql.
-- migrate:up
ALTER TABLE model_settings ADD COLUMN api_format TEXT NOT NULL DEFAULT 'openai_chat';
ALTER TABLE model_settings ADD COLUMN auth_header TEXT;
ALTER TABLE model_settings ADD COLUMN auth_scheme TEXT;

-- migrate:down
ALTER TABLE model_settings DROP COLUMN auth_scheme;
ALTER TABLE model_settings DROP COLUMN auth_header;
ALTER TABLE model_settings DROP COLUMN api_format;
