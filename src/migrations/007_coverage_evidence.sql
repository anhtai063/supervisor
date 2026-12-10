CREATE UNIQUE INDEX manifest_task_identity ON manifest_tasks(workflow_id, manifest_revision, task_id, revision);

CREATE TABLE coverage_evidence (
    workflow_id INTEGER NOT NULL,
    manifest_revision INTEGER NOT NULL,
    task_id TEXT NOT NULL,
    task_revision INTEGER NOT NULL,
    commit_oid TEXT NOT NULL CHECK (length(commit_oid) = 40 AND commit_oid NOT GLOB '*[^0-9a-f]*'),
    verification_profile TEXT NOT NULL CHECK (length(verification_profile) = 64),
    session_no INTEGER NOT NULL,
    round_no INTEGER NOT NULL,
    verified_at TEXT NOT NULL,
    PRIMARY KEY (workflow_id, manifest_revision, task_id, task_revision, commit_oid, verification_profile),
    UNIQUE (workflow_id, session_no, round_no),
    FOREIGN KEY (workflow_id, manifest_revision, task_id, task_revision)
        REFERENCES manifest_tasks(workflow_id, manifest_revision, task_id, revision),
    FOREIGN KEY (workflow_id, session_no, round_no) REFERENCES rounds(workflow_id, session_no, round_no)
);
