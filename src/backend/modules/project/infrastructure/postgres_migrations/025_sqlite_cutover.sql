-- Offline migration receipts. Never use historical evidence as a managed approval.
CREATE TABLE sqlite_cutovers (
    project_id uuid PRIMARY KEY REFERENCES projects(id),
    workflow_id uuid NOT NULL,
    source_digest bytea UNIQUE NOT NULL CHECK (octet_length(source_digest) = 32),
    source_version integer NOT NULL,
    snapshot bytea NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (project_id, workflow_id) REFERENCES project_workflows(project_id, id)
);

ALTER TABLE managed_report_requests ADD COLUMN sqlite_replay boolean NOT NULL DEFAULT false;
ALTER TABLE managed_report_requests ADD CONSTRAINT sqlite_replay_terminal
    CHECK (NOT sqlite_replay OR state IN ('finalized', 'interrupted'));
