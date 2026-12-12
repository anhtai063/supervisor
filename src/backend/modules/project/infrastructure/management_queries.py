"""Admin project queries. The caller owns the connection, locks and transaction."""


def git_remote(db, project):
    return db.execute('SELECT git_remote FROM projects WHERE id=%s', (project,))


def exists(db, project):
    return db.execute('SELECT 1 FROM projects WHERE id=%s', (project,))


def release_branches(db, project):
    return db.execute("SELECT review_branch,main_branch FROM project_release_branches WHERE project_id=%s", (project,))


def save_release_branches(db, project, review, main):
    return db.execute("""
                        INSERT INTO project_release_branches(project_id,review_branch,main_branch)
                        VALUES (%s,%s,%s)
                        ON CONFLICT (project_id) DO UPDATE
                        SET review_branch=excluded.review_branch, main_branch=excluded.main_branch
                        WHERE (project_release_branches.review_branch, project_release_branches.main_branch)
                              IS DISTINCT FROM (excluded.review_branch, excluded.main_branch)
                        RETURNING project_id
                    """, (project, review, main))


def workflows(db, project):
    return db.execute('SELECT id,stop_active FROM project_workflows WHERE project_id=%s ORDER BY id', (project,))


def set_workflow_stop(db, active, project, workflow):
    return db.execute("""UPDATE project_workflows SET stop_active=%s,
                    stop_generation=stop_generation+CASE WHEN %s AND NOT stop_active THEN 1 ELSE 0 END
                    WHERE project_id=%s AND id=%s RETURNING id""", (active, active, project, workflow))


def list_projects(db):
    return db.execute('SELECT id, project_key, name, git_remote, git_branch FROM projects ORDER BY project_key')


def insert_project(db, project, key, name, remote, branch):
    return db.execute('INSERT INTO projects(id,project_key,name,git_remote,git_branch) VALUES (%s,%s,%s,%s,%s)', (project, key, name, remote, branch))


def insert_workflow(db, project, workflow):
    return db.execute('INSERT INTO project_workflows(project_id,id) VALUES (%s,%s)', (project, workflow))
