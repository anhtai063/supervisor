CREATE TABLE decision_queue (
    decision_id TEXT PRIMARY KEY NOT NULL,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    request_id TEXT,
    idempotency_key TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (provider IN ('internal_llm', 'external_api', 'external_mcp')),
    state TEXT NOT NULL CHECK (state IN ('pending', 'decided', 'expired', 'ambiguous')),
    created_ms INTEGER NOT NULL,
    expires_ms INTEGER NOT NULL CHECK (expires_ms > created_ms),
    submission_id TEXT,
    action TEXT CHECK (action IN ('continue', 'blocked', 'request_fix', 'technical_review', 'split_task',
                                   'advance_phase', 'product_change', 'scope_change', 'budget_change',
                                   'permission_change', 'security_exception')),
    UNIQUE (workflow_id, idempotency_key),
    FOREIGN KEY (workflow_id, request_id) REFERENCES requests(workflow_id, request_id),
    CHECK ((state = 'decided' AND submission_id IS NOT NULL AND action IS NOT NULL) OR
           (state <> 'decided' AND submission_id IS NULL AND action IS NULL))
);

CREATE INDEX pending_decisions ON decision_queue(workflow_id, provider, state, expires_ms);
