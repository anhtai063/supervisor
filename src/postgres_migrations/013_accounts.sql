-- Individual management accounts (MP-20-01). The shared admin/viewer secrets keep working until retired.
CREATE TABLE management_accounts (
    id uuid PRIMARY KEY,
    username text NOT NULL CHECK (username ~ '^[a-z][a-z0-9._-]{2,63}$'),
    password_hash text NOT NULL CHECK (length(password_hash) BETWEEN 40 AND 512),
    role text NOT NULL CHECK (role IN ('admin', 'viewer')),
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES management_accounts(id),
    password_changed_at timestamptz NOT NULL DEFAULT now(),
    disabled_at timestamptz
);
CREATE UNIQUE INDEX management_accounts_username ON management_accounts (username);
ALTER TABLE management_sessions ADD COLUMN account_id uuid REFERENCES management_accounts(id);
CREATE INDEX management_sessions_account ON management_sessions (account_id);
ALTER TABLE management_audit ADD COLUMN actor_id uuid REFERENCES management_accounts(id);
ALTER TABLE management_audit ADD COLUMN subject_id uuid REFERENCES management_accounts(id);
