-- Generated from puspa/migrations/versions/0048_model_custom_headers.sql.
-- migrate:up
ALTER TABLE model_settings ADD COLUMN custom_header_names TEXT;

-- migrate:down
ALTER TABLE model_settings DROP COLUMN custom_header_names;
