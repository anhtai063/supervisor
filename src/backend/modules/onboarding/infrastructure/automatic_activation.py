"""PostgreSQL persistence and profile loading for automatic activation."""
import json
from pathlib import Path
from uuid import UUID

from modules.project.infrastructure.management_queries import issue_token


def load_activation_profiles(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data:
        raise ValueError("automatic activation requires project profiles")
    profile_fields = {"workflow_id", "commit", "manifest", "build_cmd", "test_cmd", "timeout"}
    if any(not isinstance(config, dict) or set(config) != profile_fields for config in data.values()):
        raise ValueError("invalid automatic activation profile")
    return {UUID(project): config for project, config in data.items()}


class AutomaticActivationStorage:
    issue_token = staticmethod(issue_token)

    @staticmethod
    def row(db, project, lock=False):
        return db.execute("""
            SELECT agent_credential,reviewer_credential,model,budget,key_id,ciphertext,state,error,review_timeout
            FROM portal_automatic_activation WHERE project_id=%s
        """ + (" FOR UPDATE" if lock else ""), (project,)).fetchone()

    @staticmethod
    def step_state(db, project, step):
        row = db.execute("SELECT state FROM project_setup_steps WHERE project_id=%s AND step=%s",
                         (project, step)).fetchone()
        return row[0] if row else "locked"

    @staticmethod
    def create(db, project, agent, reviewer, model, budget, key, data, review_timeout):
        db.execute("""
            INSERT INTO portal_automatic_activation(
                project_id,agent_credential,reviewer_credential,model,budget,key_id,ciphertext,state,review_timeout
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,'running',%s)
        """, (project, agent, reviewer, model, budget, key, data, review_timeout))

    @staticmethod
    def update(db, project, state, error=None):
        db.execute("""
            UPDATE portal_automatic_activation SET state=%s,error=%s,updated_at=now()
            WHERE project_id=%s
        """, (state, error, project))

    @staticmethod
    def running_projects(db):
        return [project for project, in db.execute("""
            SELECT project_id FROM portal_automatic_activation
            WHERE state='running' ORDER BY updated_at
        """).fetchall()]
