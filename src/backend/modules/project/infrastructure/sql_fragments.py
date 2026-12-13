"""Project-owned SQL for atomic cross-module statements.

The caller supplies r (report), q (preflight) or j (setup job). Project owns
w (workflow), t (token) and p (project). Keep these fragments static so each
authorization check and its lock execute in the caller's original statement.
"""

REPORT_JOIN = "JOIN project_workflows w ON (r.project_id, r.workflow_id) = (w.project_id, w.id)"
REPORT_ALLOWED = "NOT w.stop_active AND r.stop_generation = w.stop_generation"
EVIDENCE_JOIN = """JOIN project_workflows w ON (w.project_id, w.id) = (q.project_id, q.workflow_id)
                JOIN project_tokens t ON (t.project_id, t.digest) = (q.project_id, q.token_digest)"""
AUTHORIZATION_JOIN = """JOIN project_workflows w
                  ON (q.project_id, q.workflow_id) = (w.project_id, w.id)
                JOIN project_tokens t ON t.digest = q.token_digest AND t.project_id = q.project_id"""
PREFLIGHT_ALLOWED = """NOT w.stop_active AND w.stop_generation = q.stop_generation
                  AND t.role = 'agent' AND t.revoked_at IS NULL"""
AUTHORIZATION_LOCK = "FOR SHARE OF w, t"
EXPIRY_SCOPE = """FROM project_workflows w
                WHERE (q.project_id, q.workflow_id) = (w.project_id, w.id)"""
PREFLIGHT_REVOKED = """w.stop_active OR w.stop_generation <> q.stop_generation
                       OR NOT EXISTS (SELECT 1 FROM project_tokens t WHERE t.digest = q.token_digest
                           AND t.project_id = q.project_id AND t.role = 'agent' AND t.revoked_at IS NULL)"""

SETUP_FIELDS = "p.git_remote,p.git_branch"
SETUP_JOIN = "JOIN projects p ON p.id=j.project_id"
