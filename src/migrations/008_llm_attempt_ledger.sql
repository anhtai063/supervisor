CREATE TABLE llm_attempts (
    attempt_id TEXT PRIMARY KEY NOT NULL,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    request_id TEXT,
    round_token TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no IN (1, 2)),
    retry_parent TEXT REFERENCES llm_attempts(attempt_id),
    day TEXT NOT NULL REFERENCES llm_budget_days(day),
    outcome TEXT NOT NULL CHECK (outcome IN (
        'reserved', 'dispatching', 'not_sent', 'success', 'transport_error',
        'timeout', 'invalid_schema', 'safety_rejected', 'unknown'
    )),
    model_alias TEXT NOT NULL CHECK (model_alias IN ('strong', 'unknown')),
    prompt_version TEXT NOT NULL,
    filter_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    dispatched_at TEXT,
    finished_at TEXT,
    latency_ms INTEGER CHECK (latency_ms >= 0),
    prompt_tokens INTEGER CHECK (prompt_tokens >= 0),
    completion_tokens INTEGER CHECK (completion_tokens >= 0),
    category TEXT,
    round_write_id TEXT REFERENCES rounds(write_id),
    UNIQUE (workflow_id, round_token, attempt_no),
    FOREIGN KEY (workflow_id, request_id) REFERENCES requests(workflow_id, request_id)
);

CREATE INDEX llm_attempt_budget_outcomes ON llm_attempts(day, outcome);
