CREATE TABLE preflight_runs (
    project_id uuid NOT NULL,
    workflow_id uuid NOT NULL,
    request_id text NOT NULL CHECK (request_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    branch text NOT NULL,
    commit_sha text NOT NULL CHECK (commit_sha ~ '^[0-9a-f]{40}$'),
    profile text NOT NULL,
    token_digest bytea NOT NULL,
    stop_generation bigint NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'finished')),
    fence integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id, workflow_id, request_id),
    FOREIGN KEY (project_id, workflow_id) REFERENCES project_workflows (project_id, id),
    CHECK ((state = 'running') = (lease_until IS NOT NULL)),
    CHECK ((state = 'finished') = (result IS NOT NULL))
);

CREATE INDEX preflight_dispatch ON preflight_runs (state, created_at)
    WHERE state <> 'finished';
