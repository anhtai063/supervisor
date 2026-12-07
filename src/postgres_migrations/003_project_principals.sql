ALTER TABLE project_agent_tokens RENAME TO project_tokens;
ALTER TABLE project_tokens ADD COLUMN role text NOT NULL DEFAULT 'agent'
    CHECK (role IN ('agent', 'reviewer'));
