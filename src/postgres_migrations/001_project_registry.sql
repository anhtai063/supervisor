CREATE TABLE projects (
    id uuid PRIMARY KEY,
    project_key text UNIQUE NOT NULL CHECK (project_key ~ '^[a-z][a-z0-9-]{0,62}$'),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    description text NOT NULL DEFAULT '',
    git_remote text NOT NULL CHECK (length(btrim(git_remote)) > 0),
    git_branch text NOT NULL CHECK (length(btrim(git_branch)) > 0)
);

CREATE TABLE project_workflows (
    project_id uuid NOT NULL REFERENCES projects(id),
    id uuid NOT NULL,
    PRIMARY KEY (project_id, id)
);

CREATE TABLE project_agent_tokens (
    digest bytea PRIMARY KEY CHECK (octet_length(digest) = 32),
    project_id uuid NOT NULL REFERENCES projects(id),
    revoked_at timestamptz
);
