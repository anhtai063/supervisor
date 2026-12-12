CREATE TABLE management_sessions (
    digest bytea PRIMARY KEY,
    expires_at timestamptz NOT NULL
);
CREATE TABLE management_audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    action text NOT NULL,
    project_id uuid REFERENCES projects(id)
);
