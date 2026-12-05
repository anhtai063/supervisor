CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
);
CREATE TABLE repositories (
    id INTEGER PRIMARY KEY,
    config_key TEXT NOT NULL UNIQUE
);
CREATE TABLE workflows (
    id INTEGER PRIMARY KEY,
    repo_id INTEGER NOT NULL REFERENCES repositories(id),
    run_key TEXT NOT NULL,
    UNIQUE (repo_id, run_key)
);
CREATE TABLE sessions (
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    session_no INTEGER NOT NULL CHECK (session_no > 0),
    last_round INTEGER NOT NULL CHECK (last_round > 0),
    last_signature TEXT,
    same_count INTEGER CHECK (same_count >= 0),
    is_open INTEGER NOT NULL CHECK (is_open IN (0, 1)),
    revision INTEGER NOT NULL CHECK (revision > 0),
    PRIMARY KEY (workflow_id, session_no)
);
CREATE UNIQUE INDEX one_open_session ON sessions(workflow_id) WHERE is_open = 1;
CREATE TABLE rounds (
    id INTEGER PRIMARY KEY,
    workflow_id INTEGER NOT NULL,
    session_no INTEGER NOT NULL,
    round_no INTEGER NOT NULL CHECK (round_no > 0),
    write_id TEXT UNIQUE,
    verdict TEXT NOT NULL CHECK (verdict IN ('continue', 'blocked', 'done')),
    history_json TEXT NOT NULL,
    origin TEXT NOT NULL CHECK (origin IN ('live', 'legacy')),
    UNIQUE (workflow_id, session_no, round_no),
    FOREIGN KEY (workflow_id, session_no) REFERENCES sessions(workflow_id, session_no)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE legacy_imports (
    digest TEXT PRIMARY KEY,
    state_checksum TEXT NOT NULL,
    history_checksum TEXT NOT NULL,
    records INTEGER NOT NULL CHECK (records >= 0),
    imported_at TEXT NOT NULL
);
CREATE TABLE llm_budget_days (
    day TEXT PRIMARY KEY,
    calls INTEGER NOT NULL CHECK (calls >= 0)
);
INSERT INTO repositories VALUES (1, 'configured-repository');
INSERT INTO workflows VALUES (1, 1, 'legacy-mcp-v1');
