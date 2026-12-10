"""Setup job queue, worker lifecycle and API gating against a disposable PostgreSQL database.

Each test runs in its own schema (see test_management_api.schema_dsn). Git execution is replaced
by a stub in lifecycle tests; `execute` input validation is tested separately without Git.
"""
import threading
from uuid import uuid4

import pytest

import setup_jobs
from tests.test_management_api import ADMIN, REMOTE, VIEWER, _client, _login, _register, schema_dsn  # noqa: F401

HOSTS = {"example.test"}


def _setup(dsn):
    import psycopg

    from project_registry import ProjectRegistry

    ProjectRegistry(dsn).migrate()
    ProjectRegistry(dsn).migrate()
    admin = _login(dsn, ADMIN)
    project = _register(admin, "alpha")["id"]
    return admin, project, psycopg.connect(dsn, autocommit=True)


def _steps(db, project):
    return dict(db.execute("SELECT step,state FROM project_setup_steps WHERE project_id=%s", (project,)).fetchall())


def _jobs(db, project):
    return db.execute("SELECT step,state,evidence FROM setup_jobs WHERE project_id=%s ORDER BY created_at,id", (project,)).fetchall()


def test_enqueue_gating_and_duplicate_prevention(schema_dsn):
    import psycopg
    admin, project, db = _setup(schema_dsn)
    other = _register(admin, "beta")["id"]
    base = f"/api/admin/projects/{project}/jobs"

    assert admin.post(base, json={"step": 3}).status_code == 409  # step 2 has not passed
    for body in ({"step": 1}, {"step": 4}, {"step": True}, {"step": "2"}, {}, []):
        assert admin.post(base, json=body).status_code == 409, body
    assert _jobs(db, project) == []

    assert admin.post(base, json={"step": 2}).status_code == 202
    assert admin.post(base, json={"step": 2}).status_code == 409  # already running
    assert _steps(db, project)[2] == "running"
    listing = admin.get(base).json()
    assert [(j["step"], j["state"]) for j in listing] == [(2, "queued")]
    assert admin.get(f"/api/admin/projects/{other}/jobs").json() == []
    assert admin.post(f"/api/admin/projects/{other}/jobs", json={"step": 2}).status_code == 202  # independent project

    # The database itself refuses two active jobs for one project.
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.execute("INSERT INTO setup_jobs(id,project_id,step,revision,state) VALUES (%s,%s,2,1,'queued')", (uuid4(), project))
    audit = [r[0] for r in db.execute("SELECT action FROM management_audit WHERE project_id=%s", (project,))]
    assert audit.count("setup_enqueue") == 1  # rejected requests are not audited as enqueues


def test_viewer_cannot_enqueue_but_can_read(schema_dsn):
    admin, project, db = _setup(schema_dsn)
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    assert viewer.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 403
    assert viewer.get(f"/api/admin/projects/{project}/jobs").json() == []
    assert viewer.get(f"/api/admin/projects/{project}/setup").status_code == 200
    assert _jobs(db, project) == []


def test_concurrent_enqueues_create_exactly_one_job(schema_dsn):
    admin, project, db = _setup(schema_dsn)
    count = 12
    ready, statuses, errors = threading.Barrier(count), [], []

    def attempt(n):
        client = _login(schema_dsn, ADMIN, f"198.51.100.{n + 1}")  # distinct sources avoid login throttling
        ready.wait(20)  # all requests are released together to make the race real
        try:
            statuses.append(client.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code)
        except Exception as exc:  # an unhandled server error would surface here
            errors.append(repr(exc))

    threads = [threading.Thread(target=attempt, args=(n,)) for n in range(count)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert sorted(statuses) == [202] + [409] * (count - 1)
    assert len(_jobs(db, project)) == 1


def test_worker_runs_steps_in_order_and_unlocks_the_next(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    calls = []
    monkeypatch.setattr(setup_jobs, "execute", lambda root, p, step, remote, branch, hosts: calls.append((str(p), step, remote, branch)) or {"step": step})
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is False  # empty queue
    admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2})
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is True
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is False
    assert calls == [(project, 2, REMOTE, "main")]
    steps = _steps(db, project)
    assert (steps[2], steps[3], steps[4]) == ("passed", "pending", "locked")
    admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 3})
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is True
    steps = _steps(db, project)
    assert (steps[3], steps[4], steps[5]) == ("passed", "pending", "locked")
    # Step 4 becomes pending but has no executor yet, so it cannot be queued.
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 4}).status_code == 409
    assert [(s, st, e) for s, st, e in _jobs(db, project)] == [(2, "passed", {"step": 2}), (3, "passed", {"step": 3})]
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 409  # passed steps are not re-run


def test_failure_is_recorded_without_detail_and_retry_succeeds(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    outcomes = [ValueError("secret-looking detail https://u:p@host"), {"commit": "abc"}]

    def stub(*args):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(setup_jobs, "execute", stub)
    base = f"/api/admin/projects/{project}/jobs"
    admin.post(base, json={"step": 2})
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is True
    assert _jobs(db, project) == [(2, "failed", {"error": "execution_failed"})]  # no exception text leaks
    assert _steps(db, project)[2] == "failed" and _steps(db, project)[3] == "locked"
    assert admin.post(base, json={"step": 2}).status_code == 202  # explicit retry
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is True
    assert [(s, st) for s, st, e in _jobs(db, project)] == [(2, "failed"), (2, "passed")]
    assert _steps(db, project)[3] == "pending"


def test_interrupted_job_is_failed_on_restart_and_never_resumed(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: pytest.fail("an interrupted job must not be executed again"))
    admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2})
    db.execute("UPDATE setup_jobs SET state='running' WHERE project_id=%s", (project,))  # the worker died mid-run
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 409
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is False
    assert _jobs(db, project) == [(2, "failed", {"error": "interrupted"})]
    assert _steps(db, project)[2] == "failed"
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"ok": True})
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 202


def test_only_one_worker_runs_at_a_time(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    entered, release = threading.Event(), threading.Event()

    def slow(*args):
        entered.set()
        assert release.wait(20)
        return {"ok": True}

    monkeypatch.setattr(setup_jobs, "execute", slow)
    admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2})
    result = []
    worker = threading.Thread(target=lambda: result.append(setup_jobs.run_one(schema_dsn, "/unused", HOSTS)))
    worker.start()
    assert entered.wait(20)
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is False  # second worker backs off
    assert _jobs(db, project)[0][1] == "running"
    release.set()
    worker.join(20)
    assert result == [True] and _jobs(db, project)[0][1] == "passed"


def test_invalidation_during_execution_fences_the_result(schema_dsn, monkeypatch):
    import psycopg

    from setup_state import invalidate

    admin, project, db = _setup(schema_dsn)

    def stub(*args):
        with psycopg.connect(schema_dsn) as other:  # the step is invalidated while the job runs
            invalidate(other, project, 2)
        return {"stale": True}

    monkeypatch.setattr(setup_jobs, "execute", stub)
    admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2})
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS) is True
    assert _jobs(db, project) == [(2, "passed", {"stale": True})]  # recorded as history only
    steps = dict(db.execute("SELECT step,state FROM project_setup_steps WHERE project_id=%s", (project,)).fetchall())
    assert (steps[2], steps[3]) == ("pending", "locked")  # the stale result neither passed the step nor unlocked the next
    assert db.execute("SELECT revision FROM project_setup_steps WHERE project_id=%s AND step=2", (project,)).fetchone()[0] == 2
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 202


def test_invalidating_a_running_step_does_not_allow_a_second_active_job(schema_dsn):
    from setup_state import invalidate

    admin, project, db = _setup(schema_dsn)
    admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2})
    db.execute("UPDATE setup_jobs SET state='running' WHERE project_id=%s", (project,))
    import psycopg
    with psycopg.connect(schema_dsn) as other:
        invalidate(other, project, 2)  # step 2 is pending again while its old job still runs
    response = admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2})
    assert response.status_code == 409
    assert len(_jobs(db, project)) == 1


def test_execute_rejects_unsafe_input_before_running_git(tmp_path):
    project = uuid4()
    bad_remotes = ["http://example.test/r.git", "https://other.test/r.git", "https://u:p@example.test/r.git",
                   "https://example.test:8443/r.git", "https://example.test/r.git?x=1", "https://example.test/r.git#f",
                   "file:///tmp/repo", "ssh://git@example.test/r.git", "example.test/r.git"]
    for remote in bad_remotes:
        with pytest.raises(ValueError):
            setup_jobs.execute(tmp_path, project, 2, remote, "main", HOSTS)
    for branch in ("--help", "a..b", "-x", "", "a b"):
        with pytest.raises(ValueError):
            setup_jobs.execute(tmp_path, project, 2, REMOTE, branch, HOSTS)
    with pytest.raises(ValueError, match="unsupported step"):
        setup_jobs.execute(tmp_path, project, 9, REMOTE, "main", HOSTS)
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / str(project)).symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError, match="invalid workspace"):
        setup_jobs.execute(root, project, 2, REMOTE, "main", HOSTS)


def test_discovery_reports_only_file_presence():
    names = ["src/requirements.txt", "web/package.json", "app/App.csproj", "AGENTS.md", "README.md"]
    assert setup_jobs.discover(names) == {"python": True, "node": True, "dotnet": True, "agents": True, "commands_verified": False}
    assert setup_jobs.discover(["README.md"]) == {"python": False, "node": False, "dotnet": False, "agents": False, "commands_verified": False}


@pytest.mark.parametrize("stored_pat", [False, True])
def test_git_connection_prefers_project_credential_and_records_app_evidence(schema_dsn, monkeypatch, stored_pat):
    from credential_vault import GitAuth, Secret, git_env
    from unittest.mock import Mock

    admin, project, db = _setup(schema_dsn)
    app_auth = GitAuth("example.test", "x-access-token", Secret("installation-token"))
    vault_auth = GitAuth("example.test", "x-access-token", Secret("project-token"))
    github_app = Mock()
    github_app.resolve.return_value = app_auth
    monkeypatch.setattr("credential_vault.resolve", lambda *args: vault_auth if stored_pat else None)

    def execute(root, ident, step, remote, branch, hosts):
        assert step == 2 and str(ident) == project
        assert setup_jobs._ctx.fetch_environment() == git_env(vault_auth if stored_pat else app_auth)
        return {"commit": "a" * 40}

    monkeypatch.setattr(setup_jobs, "execute", execute)
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 202
    setup_jobs.process_next(db, "/unused", HOSTS, keyring=object(), github_app=github_app)
    evidence = {"commit": "a" * 40}
    if stored_pat:
        github_app.resolve.assert_not_called()
    else:
        github_app.resolve.assert_called_once_with(REMOTE)
        evidence["git_auth"] = "github_app"
    assert _jobs(db, project) == [(2, "passed", evidence)]
