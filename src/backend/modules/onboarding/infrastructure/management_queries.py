"""Admin onboarding queries. The caller owns the connection, locks and transaction."""


def lock_setup_steps(db, project):
    return db.execute("""
                        SELECT step,state FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE
                    """, (project,)).fetchall()


def profile(db, project):
    return db.execute("SELECT profile FROM project_environment_profiles WHERE project_id=%s", (project,)).fetchone()


def save_profile(db, project, profile):
    from psycopg.types.json import Jsonb

    db.execute("""
                        INSERT INTO project_environment_profiles(project_id,profile) VALUES (%s,%s)
                        ON CONFLICT(project_id) DO UPDATE SET profile=excluded.profile
                    """, (project, Jsonb(profile)))
