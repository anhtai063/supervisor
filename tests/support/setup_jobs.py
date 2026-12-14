"""Setup API actions and persisted state used across onboarding tests."""
from tests.bootstrap.migrations import migrate_postgres
from tests.support.management import ADMIN, login, management_client, register

HOSTS = {"example.test"}


def setup(dsn):
    import psycopg

    migrate_postgres(dsn)
    migrate_postgres(dsn)
    admin = login(dsn, ADMIN)
    project = register(admin, "alpha")["id"]
    return admin, project, psycopg.connect(dsn, autocommit=True)


def steps(db, project):
    return dict(db.execute("SELECT step,state FROM project_setup_steps WHERE project_id=%s", (project,)).fetchall())


def jobs(db, project):
    return db.execute("SELECT step,state,evidence FROM setup_jobs WHERE project_id=%s ORDER BY created_at,id", (project,)).fetchall()


def anonymous(dsn):
    return management_client(dsn, "203.0.113.4")


def revisions(db, project):
    return dict(db.execute("SELECT step,revision FROM project_setup_steps WHERE project_id=%s", (project,)).fetchall())


def queue(admin, project, step):
    response = admin.post(f"/api/admin/projects/{project}/jobs", json={"step": step})
    assert response.status_code == 202
    return response.json()["id"]


def cancel(client, project, job):
    return client.post(f"/api/admin/projects/{project}/jobs/{job}/cancel", json={})
