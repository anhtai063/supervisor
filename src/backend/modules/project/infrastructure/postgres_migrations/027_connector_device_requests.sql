CREATE TABLE connector_device_requests (
    code_hash bytea PRIMARY KEY,
    secret_hash bytea NOT NULL,
    source text NOT NULL,
    git_remote text NOT NULL,
    device_name text NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT (clock_timestamp() + interval '5 minutes'),
    project_id uuid,
    workflow_id uuid,
    stop_generation bigint,
    FOREIGN KEY (project_id, workflow_id) REFERENCES project_workflows(project_id, id)
);
CREATE INDEX connector_request_expiry ON connector_device_requests(expires_at);
