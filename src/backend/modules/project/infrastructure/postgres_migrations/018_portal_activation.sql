CREATE TABLE portal_workflow_activation (
    project_id uuid PRIMARY KEY,
    workflow_id uuid NOT NULL,
    agent jsonb NOT NULL,
    reviewer jsonb,
    proof jsonb,
    activated_at timestamptz,
    FOREIGN KEY (project_id, workflow_id) REFERENCES project_workflows(project_id, id)
);
