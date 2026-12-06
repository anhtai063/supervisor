CREATE TABLE requests (
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    request_id TEXT NOT NULL CHECK (length(request_id) BETWEEN 1 AND 128),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64 AND fingerprint NOT GLOB '*[^0-9a-f]*'),
    state TEXT NOT NULL CHECK (state IN ('registered', 'running', 'reconcile', 'finalized')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    session_no INTEGER,
    round_no INTEGER,
    response_json TEXT,
    PRIMARY KEY (workflow_id, request_id),
    UNIQUE (workflow_id, session_no, round_no),
    FOREIGN KEY (workflow_id, session_no, round_no) REFERENCES rounds(workflow_id, session_no, round_no),
    CHECK (
        (state = 'finalized' AND session_no IS NOT NULL AND round_no IS NOT NULL AND response_json IS NOT NULL) OR
        (state <> 'finalized' AND session_no IS NULL AND round_no IS NULL AND response_json IS NULL)
    )
);

CREATE TRIGGER request_updates_are_valid BEFORE UPDATE ON requests
WHEN NEW.workflow_id <> OLD.workflow_id OR NEW.request_id <> OLD.request_id
     OR NEW.fingerprint <> OLD.fingerprint OR NEW.created_at <> OLD.created_at
     OR NOT (
         (OLD.state = 'registered' AND NEW.state = 'running') OR
         (OLD.state = 'running' AND NEW.state IN ('reconcile', 'finalized'))
     )
BEGIN
    SELECT RAISE(ABORT, 'invalid request transition');
END;
