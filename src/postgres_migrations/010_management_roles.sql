ALTER TABLE management_sessions ADD COLUMN role text NOT NULL DEFAULT 'admin' CHECK (role IN ('admin','viewer'));
ALTER TABLE management_audit ADD COLUMN actor_role text CHECK (actor_role IN ('admin','viewer'));
-- Invalidate sessions issued before role enforcement.
DELETE FROM management_sessions;
ALTER TABLE project_tokens ADD COLUMN credential_id uuid UNIQUE;
ALTER TABLE project_tokens ADD COLUMN issued_at timestamptz NOT NULL DEFAULT now();
