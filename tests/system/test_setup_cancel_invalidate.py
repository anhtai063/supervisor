"""Cancelling queued setup jobs and invalidating setup steps through the management API."""
import os
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
import threading
import time
from uuid import uuid4

import pytest

from modules.onboarding.infrastructure import setup_jobs
from tests.test_management_api import ADMIN, VIEWER, _login, _register, schema_dsn  # noqa: F401
from tests.test_setup_jobs import HOSTS, _jobs, _setup, _steps


def _anonymous(dsn):
    from tests.test_management_api import _client
    return _client(dsn, "203.0.113.4")


def _revisions(db, project):
    return dict(db.execute("SELECT step,revision FROM project_setup_steps WHERE project_id=%s", (project,)).fetchall())


def _queue(admin, project, step):
    response = admin.post(f"/api/admin/projects/{project}/jobs", json={"step": step})
    assert response.status_code == 202
    return response.json()["id"]


def _cancel(client, project, job):
    return client.post(f"/api/admin/projects/{project}/jobs/{job}/cancel", json={})


def _run(dsn):
    return setup_jobs.run_one(dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ)


def test_cancelling_a_queued_job_returns_the_step_to_pending(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"ran": True})
    job = _queue(admin, project, 2)
    assert _cancel(admin, project, job).json() == {"cancelled": True}
    assert _jobs(db, project) == [(2, "failed", {"error": "cancelled"})]
    assert _steps(db, project)[2] == "pending"
    assert _run(schema_dsn) is False  # the worker never sees it
    assert _cancel(admin, project, job).status_code == 409  # already finished
    again = _queue(admin, project, 2)  # the step can be queued again and runs normally
    assert again != job and _run(schema_dsn) is True
    assert _steps(db, project)[2] == "passed"
    audit = [r[0] for r in db.execute("SELECT action FROM management_audit WHERE project_id=%s", (project,))]
    assert audit.count("setup_cancel") == 1


def test_cancel_is_admin_only_and_scoped_to_the_project(schema_dsn):
    admin, project, db = _setup(schema_dsn)
    other = _register(admin, "beta")["id"]
    job = _queue(admin, project, 2)
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    assert _cancel(viewer, project, job).status_code == 403
    assert _cancel(_anonymous(schema_dsn), project, job).status_code == 401
    assert _cancel(admin, project, "not-a-uuid").status_code == 400
    assert _cancel(admin, project, uuid4()).status_code == 404
    assert _cancel(admin, other, job).status_code == 404  # another project's route cannot touch it
    assert _jobs(db, project)[0][1] == "queued"
    assert _jobs(db, project)[0][1] == "queued"  # none of the refused requests changed it
    # Cancelling a running job is covered in test_setup_job_cancel_running.py.


def test_invalidation_resets_later_steps_and_drops_queued_jobs(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    other = _register(admin, "beta")["id"]
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"ok": True})
    for step in (2, 3):
        _queue(admin, project, step)
        assert _run(schema_dsn) is True
    before = _revisions(db, project)
    base = f"/api/admin/projects/{project}/invalidate"
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    assert viewer.post(base, json={"step": 2}).status_code == 403
    for body in ({"step": 1}, {"step": 9}, {"step": True}, {"step": "2"}, {}, []):
        assert admin.post(base, json=body).status_code == 409, body
    assert _revisions(db, project) == before  # rejected requests change nothing

    assert admin.post(base, json={"step": 3}).json() == {"invalidated": 3, "queued_jobs_cancelled": 0}
    steps = _steps(db, project)
    assert (steps[1], steps[2], steps[3], steps[4]) == ("passed", "passed", "pending", "locked")
    revisions = _revisions(db, project)
    assert revisions[2] == before[2] and revisions[3] == before[3] + 1 and revisions[8] == before[8] + 1

    _queue(admin, project, 3)  # a queued job is dropped when its step is invalidated again
    assert admin.post(base, json={"step": 2}).json() == {"invalidated": 2, "queued_jobs_cancelled": 1}
    assert [j for j in _jobs(db, project) if j[1] == "failed"][-1] == (3, "failed", {"error": "invalidated"})
    steps = _steps(db, project)
    assert (steps[2], steps[3], steps[4]) == ("pending", "locked", "locked")
    assert _run(schema_dsn) is False
    assert _steps(db, other)[2] == "pending" and _revisions(db, other)[2] == 1  # other project untouched
    assert admin.post(base, json={"step": 4}).status_code == 409  # step 3 is no longer passed
    audit = [r[0] for r in db.execute("SELECT action FROM management_audit WHERE project_id=%s", (project,))]
    assert audit.count("setup_invalidate") == 2


def test_invalidating_while_a_job_runs_blocks_new_jobs_until_it_ends(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    entered, release = threading.Event(), threading.Event()

    def slow(*args):
        entered.set()
        assert release.wait(20)
        return {"stale": True}

    monkeypatch.setattr(setup_jobs, "execute", slow)
    _queue(admin, project, 2)
    worker = threading.Thread(target=lambda: _run(schema_dsn))
    worker.start()
    assert entered.wait(20)
    assert admin.post(f"/api/admin/projects/{project}/invalidate", json={"step": 2}).status_code == 200
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 409  # old job still active
    release.set()
    worker.join(20)
    assert _steps(db, project)[2] == "pending" and _steps(db, project)[3] == "locked"  # stale result discarded
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"fresh": True})
    _queue(admin, project, 2)
    assert _run(schema_dsn) is True and _steps(db, project)[2] == "passed"


RACE_WORK_SEC = 0.15   # how long the stub command runs
RACE_STEP_SEC = 0.03   # start offset between the two threads grows by this much per round
RACE_QUEUED_ROUNDS = 4  # rounds where the worker starts late, so the cancel meets a queued job


def _audit(db, project):
    return [r[0] for r in db.execute("SELECT action FROM management_audit WHERE project_id=%s", (project,))]


def _assert_race_outcome(db, project, status, ran, worker_result):
    """One cancel-versus-worker race ends in exactly one of the three documented outcomes, never a mix.

    The stub command never polls for cancellation, so it always runs to completion once the worker has
    claimed the job; what differs is whether the cancel arrived before the claim, during the run, or after.
    """
    (step, state, evidence), = _jobs(db, project)  # exactly one job row, nothing duplicated or lost
    steps = _steps(db, project)
    flagged = db.execute("SELECT cancel_requested_at IS NOT NULL FROM setup_jobs WHERE project_id=%s", (project,)).fetchone()[0]
    audit = _audit(db, project)
    assert step == 2 and state in ("failed", "passed"), "the job must be finished, not left queued or running"
    assert steps[2] in ("pending", "passed") and steps[3] in ("locked", "pending"), "no step may be left running"
    if status == 200:
        # Queued cancellation: the worker never claimed it, so the command did not run and no flag was needed.
        assert not ran and worker_result is False
        assert (state, evidence, flagged) == ("failed", {"error": "cancelled"}, False)
        assert (steps[2], steps[3]) == ("pending", "locked")
        assert audit.count("setup_cancel") == 1 and "setup_cancel_request" not in audit
    elif status == 202:
        # Running cancellation: the durable flag is set, the worker still finished the job, and the
        # result that the command produced was discarded: the step is not passed and nothing is unlocked.
        assert ran and worker_result is True
        assert (state, evidence, flagged) == ("failed", {"error": "cancelled"}, True)
        assert (steps[2], steps[3]) == ("pending", "locked")
        assert audit.count("setup_cancel_request") == 1 and "setup_cancel" not in audit
    else:
        # The job completed before the cancellation was processed: the valid result stands untouched.
        assert status == 409 and ran and worker_result is True
        assert (state, evidence, flagged) == ("passed", {"ok": True}, False)
        assert (steps[2], steps[3]) == ("passed", "pending")
        assert "setup_cancel" not in audit and "setup_cancel_request" not in audit


def test_cancel_racing_the_worker_is_all_or_nothing(schema_dsn, monkeypatch):
    admin, _, db = _setup(schema_dsn)
    calls = []
    def command(root, project, step, *a):
        calls.append(str(project))
        time.sleep(RACE_WORK_SEC)  # a command that takes a moment, so a cancel can land while it runs
        return {"ok": True}

    monkeypatch.setattr(setup_jobs, "execute", command)
    outcomes = set()
    for n in range(14):
        project = _register(admin, f"race-{n}")["id"]
        job = _queue(admin, project, 2)
        barrier, result, errors = threading.Barrier(2), {}, []
        lead = (n - RACE_QUEUED_ROUNDS) * RACE_STEP_SEC  # < 0: worker starts late; > 0: cancel starts late

        def worker():
            barrier.wait(20)
            time.sleep(max(0.0, -lead))  # early rounds: the cancel arrives while the job is still queued
            try:
                result["worker"] = _run(schema_dsn)
            except Exception as exc:
                errors.append(repr(exc))

        def canceller():
            client = _login(schema_dsn, ADMIN, f"192.0.2.{n + 10}")
            barrier.wait(20)
            time.sleep(max(0.0, lead))  # later rounds: while it runs, then after it finished
            try:
                result["status"] = _cancel(client, project, job).status_code
            except Exception as exc:
                errors.append(repr(exc))

        threads = [threading.Thread(target=worker), threading.Thread(target=canceller)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        assert not any(t.is_alive() for t in threads), "a racing thread did not finish"
        assert errors == [] and {"worker", "status"} <= set(result)
        assert calls.count(str(project)) <= 1, "the command must never run twice"
        _assert_race_outcome(db, project, result["status"], str(project) in calls, result["worker"])
        outcomes.add(result["status"])
    assert outcomes <= {200, 202, 409}
    assert not db.execute("SELECT 1 FROM setup_jobs WHERE state IN ('queued','running')").fetchone()


@pytest.mark.parametrize("phase, expected", [("queued", 200), ("running", 202), ("finished", 409)])
def test_each_cancellation_phase_follows_its_contract(schema_dsn, monkeypatch, phase, expected):
    """Forces each interleaving that the racing test only samples, so no branch depends on timing luck."""
    admin, project, db = _setup(schema_dsn)
    calls, entered, release = [], threading.Event(), threading.Event()

    def command(root, project_id, step, *a):
        calls.append(str(project_id))
        entered.set()
        assert release.wait(20), "the test never released the command"
        return {"ok": True}  # the command never looks at the cancel request

    monkeypatch.setattr(setup_jobs, "execute", command)
    job = _queue(admin, project, 2)
    worker, results = None, []
    if phase == "queued":
        status = _cancel(admin, project, job).status_code
        release.set()
        results.append(_run(schema_dsn))
    elif phase == "running":
        worker = threading.Thread(target=lambda: results.append(_run(schema_dsn)))
        worker.start()
        assert entered.wait(20)
        status = _cancel(admin, project, job).status_code
        release.set()
        worker.join(30)
    else:
        release.set()
        results.append(_run(schema_dsn))
        status = _cancel(admin, project, job).status_code
    assert worker is None or not worker.is_alive(), "the worker thread did not finish"
    assert status == expected and len(results) == 1
    _assert_race_outcome(db, project, status, str(project) in calls, results[0])


def test_cancel_racing_invalidation_cannot_deadlock_or_corrupt_state(schema_dsn):
    admin, _, db = _setup(schema_dsn)
    for n in range(14):
        project = _register(admin, f"inv-{n}")["id"]
        job = _queue(admin, project, 2)
        barrier, result, errors = threading.Barrier(2), {}, []

        def cancel_job():
            client = _login(schema_dsn, ADMIN, f"192.0.2.{n + 40}")
            barrier.wait(20)
            try:
                result["cancel"] = _cancel(client, project, job).status_code
            except Exception as exc:
                errors.append(repr(exc))

        def invalidate_step():
            client = _login(schema_dsn, ADMIN, f"192.0.2.{n + 80}")
            barrier.wait(20)
            try:
                result["invalidate"] = client.post(f"/api/admin/projects/{project}/invalidate", json={"step": 2}).status_code
            except Exception as exc:
                errors.append(repr(exc))

        threads = [threading.Thread(target=cancel_job), threading.Thread(target=invalidate_step)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        assert errors == [] and result["invalidate"] == 200
        expected = {200: "cancelled", 409: "invalidated"}[result["cancel"]]
        assert _jobs(db, project) == [(2, "failed", {"error": expected})]
        assert _steps(db, project)[2] == "pending" and _revisions(db, project)[2] == 2
