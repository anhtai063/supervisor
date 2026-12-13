"""Workflow state owned by Project. Callers supply the current transaction."""


def update_stop(db, project_id, workflow_id, active):
    return db.execute(
        "UPDATE project_workflows SET stop_active = %s, "
        "stop_generation = stop_generation + CASE WHEN %s AND NOT stop_active THEN 1 ELSE 0 END "
        "WHERE project_id = %s AND id = %s",
        (active, active, project_id, workflow_id),
    )


def read_stop(db, project_id, workflow_id):
    return db.execute(
        "SELECT stop_active FROM project_workflows WHERE project_id = %s AND id = %s",
        (project_id, workflow_id),
    ).fetchone()


def lock_for_claim(db, project_id, workflow_id):
    return db.execute(
        "SELECT stop_active, stop_generation FROM project_workflows "
        "WHERE project_id = %s AND id = %s FOR NO KEY UPDATE",
        (project_id, workflow_id),
    ).fetchone()


def advance_round(db, project_id, workflow_id):
    return db.execute(
        "UPDATE project_workflows SET session_rounds = session_rounds + 1 "
        "WHERE project_id = %s AND id = %s "
        "RETURNING session_rounds, last_signature, same_error_count", (project_id, workflow_id),
    ).fetchone()


def read_session(db, project_id, workflow_id):
    return db.execute(
        "SELECT session_rounds, last_signature, same_error_count FROM project_workflows "
        "WHERE project_id = %s AND id = %s", (project_id, workflow_id),
    ).fetchone()


def lock_for_stop(db, project_id, workflow_id):
    return db.execute(
        "SELECT stop_active FROM project_workflows WHERE project_id = %s AND id = %s FOR NO KEY UPDATE",
        (project_id, workflow_id),
    ).fetchone()


def close_session(db, project_id, workflow_id):
    db.execute(
        "UPDATE project_workflows SET session_rounds = 0, last_signature = NULL, same_error_count = 0 "
        "WHERE project_id = %s AND id = %s", (project_id, workflow_id),
    )


def lock_for_verification(db, scope):
    return db.execute(
        "SELECT stop_generation FROM project_workflows WHERE project_id = %s AND id = %s "
        "AND NOT stop_active FOR NO KEY UPDATE", scope,
    ).fetchone()


def lock_for_review(db, project_id, workflow_id):
    return db.execute(
        "SELECT stop_active, stop_generation FROM project_workflows "
        "WHERE (project_id, id) = (%s, %s) FOR NO KEY UPDATE", (project_id, workflow_id),
    ).fetchone()


def lock_for_finalization(db, project_id, workflow_id):
    return db.execute(
        "SELECT stop_generation FROM project_workflows "
        "WHERE project_id = %s AND id = %s FOR NO KEY UPDATE",
        (project_id, workflow_id),
    ).fetchone()


def record_streak(db, project_id, workflow_id, streak):
    db.execute(
        "UPDATE project_workflows SET last_signature = %s, same_error_count = %s "
        "WHERE project_id = %s AND id = %s",
        (streak[0], streak[1], project_id, workflow_id),
    )


def lock_for_preflight(db, scope):
    return db.execute("""
                SELECT stop_active, stop_generation FROM project_workflows
                WHERE (project_id, id) = (%s, %s) FOR SHARE
            """, scope).fetchone()
