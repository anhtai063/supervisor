"""Project-side state for an offline, single-workflow import."""
from hashlib import sha256


def lock_target(db, project, workflow, expected_remote, digest):
    row = db.execute(
        "SELECT git_remote FROM projects WHERE id = %s FOR UPDATE", (project,)
    ).fetchone()
    if row != (expected_remote,):
        raise ValueError("project or Git remote mismatch")
    prior = db.execute(
        "SELECT workflow_id, source_digest, snapshot FROM sqlite_cutovers WHERE project_id = %s",
        (project,),
    ).fetchone()
    if prior is not None:
        if prior[:2] != (workflow, digest) or sha256(prior[2]).digest() != digest:
            raise ValueError("different or damaged cutover receipt")
        return False
    workflows = db.execute(
        "SELECT id, stop_active, session_rounds, last_signature, same_error_count "
        "FROM project_workflows WHERE project_id = %s FOR UPDATE", (project,),
    ).fetchall()
    if workflows != [(workflow, True, 0, None, 0)]:
        raise ValueError("target must be a fresh single-workflow project with STOP active")
    if db.execute("SELECT 1 FROM project_budget_days WHERE project_id=%s LIMIT 1", (project,)).fetchone():
        raise ValueError("target project already has budget history")
    return True


def save_cutover(db, project, workflow, snapshot, archive, digest):
    for day in snapshot["llm_budget_days"]:
        if day["calls"]:
            db.execute("INSERT INTO project_budget_days (project_id, utc_day, used) VALUES (%s,%s,%s)",
                       (project, day["day"], day["calls"]))
    for session in snapshot["sessions"]:
        if session["is_open"]:
            db.execute(
                "UPDATE project_workflows SET session_rounds=%s, last_signature=%s, same_error_count=%s "
                "WHERE project_id=%s AND id=%s AND stop_active",
                (session["last_round"], session["last_signature"], session["same_count"] or 0, project, workflow),
            )
    version = max(row["version"] for row in snapshot["schema_migrations"])
    db.execute(
        "INSERT INTO sqlite_cutovers(project_id,workflow_id,source_digest,source_version,snapshot) "
        "VALUES (%s,%s,%s,%s,%s)", (project, workflow, digest, version, archive),
    )
    saved = db.execute("SELECT snapshot FROM sqlite_cutovers WHERE project_id=%s", (project,)).fetchone()
    if saved is None or sha256(saved[0]).digest() != digest:
        raise ValueError("snapshot readback mismatch")
