ALTER TABLE project_tokens
    ADD COLUMN connector_name text,
    ADD COLUMN connector_workflow_id uuid,
    ADD FOREIGN KEY (project_id, connector_workflow_id) REFERENCES project_workflows(project_id, id),
    ADD CHECK (
        (connector_name IS NULL AND connector_workflow_id IS NULL) OR
        (connector_name IS NOT NULL AND connector_workflow_id IS NOT NULL
         AND credential_id IS NOT NULL AND role = 'agent')
    );

CREATE TABLE project_connector_codes (
    digest bytea PRIMARY KEY CHECK (octet_length(digest) = 32),
    project_id uuid NOT NULL,
    workflow_id uuid NOT NULL,
    stop_generation bigint NOT NULL,
    device_name text NOT NULL,
    replaces uuid REFERENCES project_tokens(credential_id),
    expires_at timestamptz NOT NULL DEFAULT (clock_timestamp() + interval '5 minutes'),
    FOREIGN KEY (project_id, workflow_id) REFERENCES project_workflows(project_id, id)
);
CREATE INDEX project_connector_expiry ON project_connector_codes(project_id, expires_at);
