-- =============================================================================
-- 095: OIDC federation scopes, password-setup provisioning & comment threading
-- =============================================================================
-- 1. Partial unique index on users.orcid_id so ORCID acts as a persistent cross-app
--    researcher anchor (GA4GH / APICURON) without breaking NULLs.
-- 2. Password-setup token columns on users so scope admins can provision accounts for
--    collaborating platforms (e.g. KGDB) with a 7-day single-use setup link.
-- 3. Optional parent_id on review_item_comments for threaded discussions (immutable
--    once set, guarded by review_item_comments_guard).
-- 4. Allow standard OIDC scopes ('openid', 'profile', 'email') on OAuth PAT rows in
--    personal_access_tokens so Gene Curator's OAuth 2.1 + PKCE server doubles as an
--    OIDC identity provider without altering MCP 'read'/'write' semantics.
-- Idempotent; records itself in schema_migrations.
-- =============================================================================

CREATE UNIQUE INDEX IF NOT EXISTS uq_users_orcid_id
    ON users (orcid_id)
    WHERE orcid_id IS NOT NULL;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS password_setup_token_hash CHAR(64),
    ADD COLUMN IF NOT EXISTS password_setup_expires_at TIMESTAMPTZ;

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_password_setup_token_hash
    ON users (password_setup_token_hash)
    WHERE password_setup_token_hash IS NOT NULL;

ALTER TABLE review_item_comments
    ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES review_item_comments(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_review_item_comments_parent
    ON review_item_comments (parent_id)
    WHERE parent_id IS NOT NULL;

CREATE OR REPLACE FUNCTION review_item_comments_guard()
RETURNS TRIGGER AS $$
BEGIN
    IF NEW.id <> OLD.id
       OR NEW.curation_id <> OLD.curation_id
       OR NEW.review_id IS DISTINCT FROM OLD.review_id
       OR NEW.parent_id IS DISTINCT FROM OLD.parent_id
       OR NEW.item_path <> OLD.item_path
       OR NEW.kind <> OLD.kind
       OR NEW.author_id <> OLD.author_id
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'review comment anchor and authorship are immutable'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.body <> OLD.body AND OLD.author_id IS DISTINCT FROM get_current_user_uuid() THEN
        RAISE EXCEPTION 'only the author may edit a review comment'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.updated_at := NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

ALTER TABLE personal_access_tokens
    DROP CONSTRAINT IF EXISTS personal_access_tokens_scopes_check;

ALTER TABLE personal_access_tokens
    ADD CONSTRAINT personal_access_tokens_scopes_check
    CHECK (
        scopes <@ ARRAY['read', 'write', 'openid', 'profile', 'email']::TEXT[]
        AND cardinality(scopes) > 0
    );

INSERT INTO schema_migrations (filename)
VALUES ('095_federation_and_comment_threading.sql')
ON CONFLICT DO NOTHING;
