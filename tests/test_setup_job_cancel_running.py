"""MP-30-02: cancelling a running setup job (durable request, cooperative stop, races, descendants).

PostgreSQL tests use one schema each (see test_management_api.schema_dsn). Process tests use a fake
`git` on PATH that starts real descendants.
"""
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
import os
import signal
import stat
import threading
import time
from uuid import uuid4

import pytest

if os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN"):
    import psycopg

from modules.onboarding.infrastructure import setup_jobs
from modules.onboarding.infrastructure.setup_state import invalidate
from tests.test_management_api import ADMIN, VIEWER, _login, _register, schema_dsn  # noqa: F401
from tests.test_setup_cancel_invalidate import _anonymous, _cancel, _queue, _revisions
from tests.test_setup_jobs import HOSTS, _jobs, _setup, _steps


def _row(db, job):
    return db.execute("SELECT state,evidence,cancel_requested_at IS NOT NULL FROM setup_jobs WHERE id=%s", (job,)).fetchone()


def _start_worker(dsn, result):
    thread = threading.Thread(target=lambda: result.append(setup_jobs.run_one(dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ)))
    thread.start()
    return thread


def _wait_for(predicate, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _blocking_execute(entered):
    """A stub that behaves like a long command: it runs until it notices the cancel request."""
    def run(*args):
        entered.set()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            setup_jobs.raise_if_cancelled()
            time.sleep(0.02)
        raise AssertionError("the cancel request was never seen")
    return run


# -- API ---------------------------------------------------------------------------------------

def test_running_job_cancel_is_a_durable_request_and_the_worker_ends_it(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    entered = threading.Event()
    monkeypatch.setattr(setup_jobs, "execute", _blocking_execute(entered))
    job = _queue(admin, project, 2)
    result = []
    worker = _start_worker(schema_dsn, result)
    assert entered.wait(20)
    assert _row(db, job) == ("running", None, False)

    response = _cancel(admin, project, job)
    assert (response.status_code, response.json()) == (202, {"cancelling": True})
    worker.join(20)
    assert not worker.is_alive() and result == [True]
    assert _row(db, job) == ("failed", {"error": "cancelled"}, True)
    assert _steps(db, project)[2] == "pending" and _steps(db, project)[3] == "locked"
    assert _cancel(admin, project, job).status_code == 409  # finished now
    again = _queue(admin, project, 2)  # the step can be run again
    assert again != job
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"ok": True})
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is True
    assert _steps(db, project)[2] == "passed" and _steps(db, project)[3] == "pending"
    actions = [r[0] for r in db.execute("SELECT action FROM management_audit WHERE project_id=%s", (project,))]
    assert actions.count("setup_cancel_request") == 1 and "setup_cancel" not in actions


def test_request_is_stored_even_without_a_worker_and_is_idempotent(schema_dsn):
    admin, project, db = _setup(schema_dsn)
    job = _queue(admin, project, 2)
    db.execute("UPDATE setup_jobs SET state='running' WHERE id=%s", (job,))
    first = _cancel(admin, project, job)
    stamp = db.execute("SELECT cancel_requested_at FROM setup_jobs WHERE id=%s", (job,)).fetchone()[0]
    second = _cancel(admin, project, job)
    assert (first.status_code, second.status_code) == (202, 202)
    assert db.execute("SELECT cancel_requested_at FROM setup_jobs WHERE id=%s", (job,)).fetchone()[0] == stamp  # first request wins
    listing = admin.get(f"/api/admin/projects/{project}/jobs").json()
    assert [(j["state"], j["cancel_requested"]) for j in listing] == [("running", True)]
    assert _steps(db, project)[2] == "running"  # nothing changes until the worker (or a restart) ends it


def test_authorization_and_scoping_for_running_jobs(schema_dsn):
    admin, project, db = _setup(schema_dsn)
    other = _register(admin, "beta")["id"]
    job = _queue(admin, project, 2)
    db.execute("UPDATE setup_jobs SET state='running' WHERE id=%s", (job,))
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    assert _cancel(viewer, project, job).status_code == 403
    assert _cancel(_anonymous(schema_dsn), project, job).status_code == 401
    assert _cancel(admin, other, job).status_code == 404  # another project's route cannot touch it
    assert _cancel(admin, project, uuid4()).status_code == 404
    assert _row(db, job)[2] is False  # none of the refused requests stored anything
    db.execute("UPDATE setup_jobs SET state='passed' WHERE id=%s", (job,))
    assert _cancel(admin, project, job).status_code == 409
    assert _row(db, job)[2] is False


# -- restart -----------------------------------------------------------------------------------

def test_restart_ends_a_cancel_requested_job_as_cancelled_and_others_as_interrupted(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: pytest.fail("a stopped job must not be executed again"))
    job = _queue(admin, project, 2)
    db.execute("UPDATE setup_jobs SET state='running' WHERE id=%s", (job,))  # the worker died mid-run
    assert _cancel(admin, project, job).status_code == 202
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is False
    assert _row(db, job) == ("failed", {"error": "cancelled"}, True)
    assert _steps(db, project)[2] == "pending"  # cancelled, not failed

    job2 = _queue(admin, project, 2)
    db.execute("UPDATE setup_jobs SET state='running' WHERE id=%s", (job2,))
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is False
    assert _row(db, job2) == ("failed", {"error": "interrupted"}, False)
    assert _steps(db, project)[2] == "failed"


# -- races -------------------------------------------------------------------------------------

def test_cancel_requested_after_the_work_finished_still_wins(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    job = _queue(admin, project, 2)

    def finishes_after_the_request(*args):
        with psycopg.connect(schema_dsn) as other:
            assert setup_jobs.cancel(other, project, job) == "cancelling"
        return {"commit": "x"}  # the work itself succeeds and never looks at the request

    monkeypatch.setattr(setup_jobs, "execute", finishes_after_the_request)
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is True
    assert _row(db, job) == ("failed", {"error": "cancelled"}, True)  # never 'passed'
    assert (_steps(db, project)[2], _steps(db, project)[3]) == ("pending", "locked")


def test_cancel_and_invalidate_of_a_running_job_keep_the_revision_fence(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    entered = threading.Event()
    monkeypatch.setattr(setup_jobs, "execute", _blocking_execute(entered))
    job = _queue(admin, project, 2)
    result = []
    worker = _start_worker(schema_dsn, result)
    assert entered.wait(20)
    with psycopg.connect(schema_dsn) as other:
        invalidate(other, project, 2)  # step 2 is pending again at revision 2
    revisions = _revisions(db, project)
    assert _cancel(admin, project, job).status_code == 202
    worker.join(20)
    assert result == [True]
    assert _row(db, job) == ("failed", {"error": "cancelled"}, True)
    assert _revisions(db, project) == revisions  # the stopped job changed no revision
    assert (_steps(db, project)[2], _steps(db, project)[3]) == ("pending", "locked")
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 202  # only after it ended


@pytest.mark.parametrize("round_", range(12))
def test_cancel_versus_completion_race_never_passes_an_accepted_cancel(schema_dsn, monkeypatch, round_):
    admin, project, db = _setup(schema_dsn)
    job = _queue(admin, project, 2)
    go = threading.Barrier(2)
    outcome = {}

    def finish_together(*args):
        go.wait(20)
        return {"ok": True}

    monkeypatch.setattr(setup_jobs, "execute", finish_together)

    def worker():
        outcome["worker"] = setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ)

    def canceller():
        go.wait(20)
        with psycopg.connect(schema_dsn) as other:
            try:
                outcome["cancel"] = setup_jobs.cancel(other, project, job)
            except ValueError:
                outcome["cancel"] = "too late"

    threads = [threading.Thread(target=worker), threading.Thread(target=canceller)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads) and outcome["worker"] is True
    state, evidence, flagged = _row(db, job)
    steps = _steps(db, project)
    if outcome["cancel"] == "cancelling":  # accepted: the job must not have passed anything
        assert (state, evidence, flagged) == ("failed", {"error": "cancelled"}, True)
        assert (steps[2], steps[3]) == ("pending", "locked")
    else:  # refused because it had already finished: the cancel left no trace
        assert outcome["cancel"] == "too late"
        assert (state, flagged) == ("passed", False)
        assert (steps[2], steps[3]) == ("passed", "pending")


def test_simultaneous_cancel_requests_for_one_running_job_are_all_accepted(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    entered = threading.Event()
    monkeypatch.setattr(setup_jobs, "execute", _blocking_execute(entered))
    job = _queue(admin, project, 2)
    result = []
    worker = _start_worker(schema_dsn, result)
    assert entered.wait(20)
    codes = []
    start = threading.Barrier(8)

    def ask():
        start.wait(20)
        codes.append(_cancel(admin, project, job).status_code)

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    worker.join(20)
    assert sorted(set(codes)) in ([202], [202, 409])  # 409 only for a request that arrived after the job ended
    assert _row(db, job) == ("failed", {"error": "cancelled"}, True) and _steps(db, project)[2] == "pending"


# -- process control (real processes, POSIX) ------------------------------------------------------

posix_only = pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX; Windows uses taskkill /T and needs its own run")

FAKE_GIT = """#!/bin/sh
# Fake git: `clone` creates the target, starts a stubborn child (ignores SIGTERM) and a grandchild, then waits.
case "$*" in
  *clone*)
    for last; do target="$last"; done
    mkdir -p "$target" && echo partial > "$target/HEAD"
    ( trap '' TERM; sh -c 'echo $$ > "@PIDS@/grandchild"; sleep 300' & echo $$ > "@PIDS@/child"; sleep 300 ) &
    sleep 300
    ;;
  *) exit 0 ;;
esac
"""


def _fake_git(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    pids = tmp_path / "pids"
    bin_dir.mkdir()
    pids.mkdir()
    script = bin_dir / "git"
    script.write_text(FAKE_GIT.replace("@PIDS@", str(pids)))  # the executor passes a fixed environment, so bake the path in
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(setup_jobs, "_TERM_GRACE_SEC", 0.5)
    monkeypatch.setattr(setup_jobs, "_CANCEL_POLL_SEC", 0.05)
    return pids


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie still answers signal 0
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


@posix_only
def test_cancel_terminates_the_command_and_every_descendant_and_removes_the_partial_clone(tmp_path, monkeypatch):
    pids = _fake_git(tmp_path, monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    project = uuid4()
    flag = threading.Event()
    outcome = []

    def run():
        setup_jobs._ctx.check = flag.is_set  # the cancel check is per thread, like in the worker
        try:
            setup_jobs.execute(root, project, 2, "https://example.test/o/r.git", "main", HOSTS, os.environ)
        except BaseException as exc:  # noqa: BLE001
            outcome.append(type(exc))

    thread = threading.Thread(target=run)
    thread.start()
    assert _wait_for(lambda: (pids / "grandchild").exists() and (pids / "child").exists())
    watched = [int((pids / n).read_text()) for n in ("child", "grandchild")]
    assert all(_alive(p) for p in watched)
    assert (root / str(project)).exists()
    flag.set()
    thread.join(20)
    assert not thread.is_alive() and outcome == [setup_jobs.JobCancelled]
    assert _wait_for(lambda: not any(_alive(p) for p in watched), 5), "a descendant survived the cancel"
    assert not (root / str(project)).exists()  # a retry starts clean


@posix_only
def test_timeout_also_terminates_descendants(tmp_path, monkeypatch):
    pids = _fake_git(tmp_path, monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    project = uuid4()
    setup_jobs._ctx.limits = setup_jobs.JobLimits(timeout_sec=1)
    try:
        with pytest.raises(setup_jobs.JobLimitExceeded) as caught:
            setup_jobs.execute(root, project, 2, "https://example.test/o/r.git", "main", HOSTS, os.environ)
    finally:
        setup_jobs._ctx.limits = None
    assert caught.value.code == "timeout"
    watched = [int((pids / n).read_text()) for n in ("child", "grandchild")]
    assert _wait_for(lambda: not any(_alive(p) for p in watched), 5)
    assert not (root / str(project)).exists()


@posix_only
def test_a_cancel_seen_before_the_command_starts_runs_nothing(tmp_path, monkeypatch):
    pids = _fake_git(tmp_path, monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    project = uuid4()
    setup_jobs._ctx.check = lambda: True
    try:
        with pytest.raises(setup_jobs.JobCancelled):
            setup_jobs.execute(root, project, 2, "https://example.test/o/r.git", "main", HOSTS, os.environ)
    finally:
        setup_jobs._ctx.check = None
    assert not list(pids.iterdir()) and not (root / str(project)).exists()


@posix_only
def test_a_normal_command_is_unchanged_by_the_cancel_machinery(tmp_path, monkeypatch):
    out = setup_jobs._run_command(["sh", "-c", "printf hello"], env=dict(os.environ), cwd=tmp_path, timeout=10)
    assert out == b"hello"
    with pytest.raises(setup_jobs.subprocess.CalledProcessError):
        setup_jobs._run_command(["sh", "-c", "exit 3"], env=dict(os.environ), cwd=tmp_path, timeout=10)
