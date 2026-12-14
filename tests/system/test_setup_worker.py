"""MP-30-01: supervised setup worker lifecycle (PostgreSQL tests use one temporary schema per test)."""
import os
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
import signal
import threading
import time

import pytest

from modules.onboarding.infrastructure import setup_jobs
from modules.bootstrap.interface import setup_worker
from modules.onboarding.application.setup_worker import WorkerAlreadyRunning, WorkerLost
from tests.test_management_api import ADMIN, schema_dsn  # noqa: F401
from tests.test_setup_jobs import HOSTS, _jobs, _setup, _steps


def worker_for(dsn, **kw):
    return setup_worker.build_worker(dsn, "/unused", HOSTS, **{"poll_interval": 0.05, **kw})


def queue(admin, project, step=2):
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": step}).status_code == 202


# ---- no database ----

def test_main_rejects_missing_configuration(monkeypatch):
    full = {"SUPERVISOR_POSTGRES_DSN": "dbname=x", "SUPERVISOR_SETUP_ROOT": "/tmp", "SUPERVISOR_SETUP_GIT_HOSTS": "example.test"}
    assert setup_worker.main(dict(full, SUPERVISOR_SETUP_GIT_HOSTS=" , ")) == setup_worker.EXIT_CONFIG
    for key in full:
        assert setup_worker.main({k: v for k, v in full.items() if k != key}) == setup_worker.EXIT_CONFIG


def test_poll_interval_is_bounded():
    assert setup_worker.poll_interval({}) == 2.0
    assert setup_worker.poll_interval({"SUPERVISOR_SETUP_POLL_SEC": "0"}) == 0.5
    assert setup_worker.poll_interval({"SUPERVISOR_SETUP_POLL_SEC": "9999"}) == 60.0
    assert setup_worker.poll_interval({"SUPERVISOR_SETUP_POLL_SEC": "abc"}) == 2.0


def test_first_signal_requests_a_graceful_stop_and_the_second_exits():
    worker = setup_worker.build_worker("dbname=unused", "/unused", HOSTS)
    previous = setup_worker.install_signal_handlers(worker)
    try:
        handler = signal.getsignal(signal.SIGTERM)
        handler(signal.SIGTERM, None)
        assert worker.stopping
        with pytest.raises(SystemExit):
            handler(signal.SIGTERM, None)
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


# ---- PostgreSQL ----

def test_start_reconciles_interrupted_jobs_without_rerunning_them(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    queue(admin, project)
    db.execute("UPDATE setup_jobs SET state='running'")  # what a crashed worker leaves behind
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: pytest.fail("an interrupted job must not be re-executed"))
    worker = worker_for(schema_dsn)
    try:
        assert worker.start() == 1
        worker.request_stop()
        assert worker.run() == 0
    finally:
        worker.close()
    assert _jobs(db, project)[0][1:] == ("failed", {"error": "interrupted"})
    assert _steps(db, project)[2] == "failed"


def test_only_one_worker_owns_the_queue(schema_dsn):
    _setup(schema_dsn)
    first, second = worker_for(schema_dsn), worker_for(schema_dsn)
    first.start()
    try:
        with pytest.raises(WorkerAlreadyRunning):
            second.start()
        assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is False  # the one-shot runner backs off too
    finally:
        first.close()
    second.start()  # the lock is released with the connection
    second.close()


def test_main_exits_75_when_another_worker_is_running(schema_dsn):
    _setup(schema_dsn)
    owner = worker_for(schema_dsn)
    owner.start()
    try:
        env = {"SUPERVISOR_POSTGRES_DSN": schema_dsn, "SUPERVISOR_SETUP_ROOT": "/tmp", "SUPERVISOR_SETUP_GIT_HOSTS": "example.test"}
        previous = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGINT)}
        try:
            assert setup_worker.main(env) == setup_worker.EXIT_ALREADY_RUNNING
        finally:
            for number, old in previous.items():
                signal.signal(number, old)
    finally:
        owner.close()


def test_graceful_stop_finishes_the_running_job_and_takes_no_new_one(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    entered, release, runs = threading.Event(), threading.Event(), []

    def slow(root, p, step, remote, branch, hosts, process_env):
        runs.append(step)
        entered.set()
        assert release.wait(20)
        return {"ok": True}

    monkeypatch.setattr(setup_jobs, "execute", slow)
    queue(admin, project)
    worker, outcome = worker_for(schema_dsn), []
    worker.start()
    thread = threading.Thread(target=lambda: outcome.append(worker.run()))
    thread.start()
    try:
        assert entered.wait(20)
        worker.request_stop()  # SIGTERM arrives while the job is executing
        time.sleep(0.2)
        assert thread.is_alive() and _jobs(db, project)[0][1] == "running"  # it waits for the job
        release.set()
        thread.join(20)
    finally:
        release.set()
        worker.close()
    assert outcome == [1] and runs == [2]
    assert _jobs(db, project)[0][1] == "passed" and _steps(db, project)[3] == "pending"


def test_idle_worker_stops_promptly(schema_dsn):
    _setup(schema_dsn)
    worker, outcome = worker_for(schema_dsn, poll_interval=30), []
    worker.start()
    thread = threading.Thread(target=lambda: outcome.append(worker.run()))
    thread.start()
    time.sleep(0.2)
    started = time.monotonic()
    worker.request_stop()
    thread.join(5)
    worker.close()
    assert not thread.is_alive() and outcome == [0] and time.monotonic() - started < 3


def test_worker_processes_a_queued_job_then_idles(schema_dsn, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"step": a[2]})
    queue(admin, project)
    worker, outcome = worker_for(schema_dsn), []
    worker.start()
    thread = threading.Thread(target=lambda: outcome.append(worker.run()))
    thread.start()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and _jobs(db, project)[0][1] != "passed":
        time.sleep(0.05)
    worker.request_stop()
    thread.join(10)
    worker.close()
    assert outcome == [1] and _jobs(db, project)[0][1] == "passed"


def test_lost_database_connection_is_fatal_and_releases_ownership(schema_dsn):
    import psycopg
    _setup(schema_dsn)
    worker = worker_for(schema_dsn)
    worker.start()
    pid = worker._db.info.backend_pid
    with psycopg.connect(schema_dsn, autocommit=True) as other:
        other.execute("SELECT pg_terminate_backend(%s)", (pid,))
    try:
        with pytest.raises(WorkerLost):
            worker.run()
    finally:
        worker.close()
    replacement = worker_for(schema_dsn)
    replacement.start()  # the dead session's lock is gone, so a restarted worker can take over
    replacement.close()
