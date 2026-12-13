CREATE TABLE request_queue (
    sequence INTEGER PRIMARY KEY,
    workflow_id INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    commit_oid TEXT NOT NULL,
    self_blocked INTEGER NOT NULL CHECK (self_blocked IN (0, 1)),
    owner TEXT,
    fence INTEGER NOT NULL DEFAULT 0 CHECK (fence >= 0),
    UNIQUE (workflow_id, request_id),
    FOREIGN KEY (workflow_id, request_id) REFERENCES requests(workflow_id, request_id)
);

CREATE UNIQUE INDEX one_owned_request_per_workflow ON request_queue(workflow_id) WHERE owner IS NOT NULL;
