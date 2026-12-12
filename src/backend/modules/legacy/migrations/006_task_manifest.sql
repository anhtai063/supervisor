CREATE TABLE task_manifests (
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    revision INTEGER NOT NULL CHECK (revision > 0),
    baseline_oid TEXT NOT NULL CHECK (length(baseline_oid) = 40),
    digest TEXT NOT NULL CHECK (length(digest) = 64),
    approved_at TEXT NOT NULL,
    PRIMARY KEY (workflow_id, revision)
);

CREATE TABLE manifest_tasks (
    workflow_id INTEGER NOT NULL,
    manifest_revision INTEGER NOT NULL,
    task_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    required INTEGER NOT NULL CHECK (required IN (0, 1)),
    criteria TEXT NOT NULL CHECK (length(criteria) > 0),
    PRIMARY KEY (workflow_id, manifest_revision, task_id),
    FOREIGN KEY (workflow_id, manifest_revision) REFERENCES task_manifests(workflow_id, revision)
);

CREATE INDEX task_revision_history ON manifest_tasks(workflow_id, task_id, revision);
