-- Project-scoped Git credential vault (MP-20-02). Secrets are stored only as AES-256-GCM ciphertext; the
-- master key lives outside the database (SUPERVISOR_VAULT_KEYS). A revoked credential keeps its metadata
-- and loses its ciphertext.
CREATE TABLE git_credentials (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id),
    host text NOT NULL CHECK (host ~ '^[a-z0-9]([a-z0-9.-]{0,253}[a-z0-9])?$'),
    username text NOT NULL CHECK (username ~ '^[A-Za-z0-9._@-]{1,128}$'),
    ciphertext bytea NOT NULL,
    key_id text NOT NULL CHECK (key_id ~ '^[A-Za-z0-9_-]{1,32}$'),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES management_accounts(id),
    rotated_at timestamptz,
    revoked_at timestamptz,
    revoked_by uuid REFERENCES management_accounts(id),
    CHECK ((revoked_at IS NULL) = (octet_length(ciphertext) >= 29))
);
-- At most one usable credential per project and Git host.
CREATE UNIQUE INDEX git_credentials_active ON git_credentials (project_id, host) WHERE revoked_at IS NULL;
CREATE INDEX git_credentials_project ON git_credentials (project_id);
