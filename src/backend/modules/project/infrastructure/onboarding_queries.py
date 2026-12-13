"""Project data for onboarding. The caller owns the transaction and lock sequence."""


def lock_credential_digest(db, project, credential, role):
    return db.execute("""
            SELECT digest FROM project_tokens
            WHERE project_id=%s AND credential_id=%s AND role=%s AND revoked_at IS NULL
              AND connector_workflow_id IS NULL FOR SHARE
        """, (project, credential, role)).fetchone()


def lock_activation_workflow(db, project, workflow_id):
    return db.execute("""
            SELECT w.stop_active,w.stop_generation,p.project_key,p.git_remote,p.git_branch
            FROM project_workflows w JOIN projects p ON p.id=w.project_id
            WHERE w.project_id=%s AND w.id=%s FOR UPDATE OF w
        """, (project, workflow_id)).fetchone()


def workflow_stop_state(db, project, workflow):
    return db.execute("SELECT stop_active,stop_generation FROM project_workflows "
                      "WHERE project_id=%s AND id=%s", (project, workflow)).fetchone()
