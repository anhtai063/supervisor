"""Project-owned pairing and device queries. The caller owns the transaction."""


def devices(db, project):
    return db.execute("""
        SELECT credential_id, connector_name, connector_workflow_id, issued_at, revoked_at
        FROM project_tokens WHERE project_id=%s AND connector_workflow_id IS NOT NULL
        ORDER BY issued_at DESC
    """, (project,)).fetchall()


def live_device(db, project, ident):
    return db.execute("""
        SELECT connector_name, connector_workflow_id FROM project_tokens
        WHERE project_id=%s AND credential_id=%s AND connector_workflow_id IS NOT NULL
          AND revoked_at IS NULL
    """, (project, ident)).fetchone()


def active_workflow(db, project, workflow):
    return db.execute("""
        SELECT p.git_remote,w.stop_generation FROM projects p JOIN project_workflows w ON w.project_id=p.id
        WHERE p.id=%s AND w.id=%s AND NOT w.stop_active FOR SHARE OF w
    """, (project, workflow)).fetchone()


def store_code(db, digest, project, workflow, name, replaces, generation):
    db.execute("""
        DELETE FROM project_connector_codes WHERE project_id=%s AND expires_at <= clock_timestamp()
    """, (project,))
    return db.execute("""
        INSERT INTO project_connector_codes(digest,project_id,workflow_id,device_name,replaces,stop_generation)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING expires_at
    """, (digest, project, workflow, name, replaces, generation)).fetchone()[0]


def lock_code(db, digest):
    return db.execute("""
        SELECT project_id,workflow_id,device_name,replaces,stop_generation FROM project_connector_codes
        WHERE digest=%s AND expires_at > clock_timestamp() FOR UPDATE
    """, (digest,)).fetchone()


def consume_code(db, digest):
    return db.execute("""
        DELETE FROM project_connector_codes WHERE digest=%s AND expires_at > clock_timestamp()
        RETURNING project_id
    """, (digest,)).fetchone()
