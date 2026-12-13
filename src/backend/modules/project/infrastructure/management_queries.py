"""Admin project queries. The caller owns the connection, locks and transaction."""


def git_remote(db, project):
    return db.execute('SELECT git_remote FROM projects WHERE id=%s', (project,)).fetchone()


def exists(db, project):
    return db.execute('SELECT 1 FROM projects WHERE id=%s', (project,)).fetchone()


def lock_project(db, project_id):
    return db.execute("SELECT 1 FROM projects WHERE id=%s FOR SHARE", (project_id,)).fetchone()


def credentials(db, project):
    return list(db.execute("""
        SELECT credential_id,role,issued_at,revoked_at FROM project_tokens
        WHERE project_id=%s AND credential_id IS NOT NULL AND connector_workflow_id IS NULL
        ORDER BY issued_at DESC
    """, (project,)))


def issue_token(db, token_digest, project, kind, ident, *, connector_name=None, connector_workflow_id=None):
    db.execute("""
        INSERT INTO project_tokens(digest,project_id,role,credential_id,connector_name,connector_workflow_id)
        VALUES (%s,%s,%s,%s,%s,%s)
    """, (token_digest, project, kind, ident, connector_name, connector_workflow_id))


def revoke_token(db, project, ident):
    return db.execute('UPDATE project_tokens SET revoked_at=now() WHERE project_id=%s AND credential_id=%s AND revoked_at IS NULL RETURNING credential_id', (project, ident)).fetchone()


def release_branches(db, project):
    return db.execute(
        "SELECT review_branch,main_branch,release_mode,auto_merge FROM project_release_branches WHERE project_id=%s",
        (project,),
    ).fetchone()


def save_release_branches(db, project, review, main, mode, auto_merge):
    return db.execute("""
                        INSERT INTO project_release_branches AS current_policy
                            (project_id,review_branch,main_branch,release_mode,auto_merge)
                        VALUES (%s,%s,%s,%s,%s)
                        ON CONFLICT (project_id) DO UPDATE
                        SET review_branch=excluded.review_branch, main_branch=excluded.main_branch,
                            release_mode=excluded.release_mode, auto_merge=excluded.auto_merge
                        WHERE (current_policy.review_branch, current_policy.main_branch,
                               current_policy.release_mode, current_policy.auto_merge)
                              IS DISTINCT FROM (excluded.review_branch, excluded.main_branch,
                                                excluded.release_mode, excluded.auto_merge)
                        RETURNING project_id
                    """, (project, review, main, mode, auto_merge)).fetchone()


def workflows(db, project):
    return list(db.execute('SELECT id,stop_active FROM project_workflows WHERE project_id=%s ORDER BY id', (project,)))


def set_workflow_stop(db, active, project, workflow):
    return db.execute("""UPDATE project_workflows SET stop_active=%s,
                    stop_generation=stop_generation+CASE WHEN %s AND NOT stop_active THEN 1 ELSE 0 END
                    WHERE project_id=%s AND id=%s RETURNING id""", (active, active, project, workflow)).fetchone()


def list_projects(db):
    return db.execute('SELECT id, project_key, name, git_remote, git_branch FROM projects ORDER BY project_key').fetchall()


def insert_project(db, project, key, name, remote, branch):
    db.execute('INSERT INTO projects(id,project_key,name,git_remote,git_branch) VALUES (%s,%s,%s,%s,%s)', (project, key, name, remote, branch))


def insert_workflow(db, project, workflow):
    db.execute('INSERT INTO project_workflows(project_id,id) VALUES (%s,%s)', (project, workflow))
