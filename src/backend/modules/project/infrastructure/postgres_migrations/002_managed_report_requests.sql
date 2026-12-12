CREATE TABLE managed_report_requests (
    project_id uuid NOT NULL,
    workflow_id uuid NOT NULL,
    request_id text NOT NULL CHECK (request_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'finalized', 'interrupted')),
    owner uuid,
    fence bigint NOT NULL DEFAULT 0 CHECK (fence >= 0),
    response jsonb CHECK (jsonb_typeof(response) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, workflow_id, request_id),
    FOREIGN KEY (project_id, workflow_id) REFERENCES project_workflows (project_id, id),
    CHECK ((state = 'running') = (owner IS NOT NULL)),
    CHECK ((state = 'finalized') = (response IS NOT NULL))
);

CREATE UNIQUE INDEX one_managed_report_owner_per_workflow
    ON managed_report_requests (project_id, workflow_id) WHERE state = 'running';
