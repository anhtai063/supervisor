ALTER TABLE decision_queue ADD COLUMN scope_id TEXT;
ALTER TABLE decision_queue ADD COLUMN context_json TEXT;
ALTER TABLE decision_queue ADD COLUMN context_digest TEXT;

CREATE INDEX decisions_by_scope ON decision_queue(workflow_id, scope_id, provider, state);
