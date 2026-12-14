"""MP-30-03: bounds on setup jobs (time, output, clone size, resources, queue) and redacted evidence.

Process tests need POSIX (rlimits, process groups). PostgreSQL tests use one schema each.
"""
from tests.bootstrap.portal import portal_verifier
import json
import logging
import os
import threading

import pytest

if os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN"):
    import psycopg

from modules.onboarding.testing.commands import fake_git as _fake_git
from modules.onboarding.testing import queue as setup_jobs
from tests.bootstrap import worker as setup_worker
from modules.onboarding.testing.queue import QueueFull
from modules.onboarding.testing.queue import JobLimitExceeded, JobLimits
from tests.support.management import register as _register
from tests.support.setup_jobs import HOSTS, jobs as _jobs, queue as _queue, setup as _setup, steps as _steps

posix_only = pytest.mark.skipif(os.name == "nt", reason="rlimits and process groups are POSIX; Windows needs its own run")


# -- configuration -----------------------------------------------------------------------------------

def test_defaults_and_valid_overrides():
    assert JobLimits.from_env({}) == JobLimits()
    assert JobLimits.from_env({"SUPERVISOR_SETUP_JOB_TIMEOUT_SEC": " 30 "}).timeout_sec == 30.0
    got = JobLimits.from_env({"SUPERVISOR_SETUP_MAX_OUTPUT_BYTES": "65536", "SUPERVISOR_SETUP_MAX_REPO_BYTES": "1048576",
                              "SUPERVISOR_SETUP_MAX_MEMORY_BYTES": "268435456", "SUPERVISOR_SETUP_MAX_QUEUED": "3"})
    assert (got.max_output_bytes, got.max_repo_bytes, got.max_memory_bytes, got.max_queued) == (65536, 1048576, 268435456, 3)
    assert JobLimits.from_env({"SUPERVISOR_SETUP_MAX_QUEUED": "  "}).max_queued == 20  # blank means default


@pytest.mark.parametrize("name,value", [
    ("SUPERVISOR_SETUP_JOB_TIMEOUT_SEC", "4"), ("SUPERVISOR_SETUP_JOB_TIMEOUT_SEC", "601"), ("SUPERVISOR_SETUP_JOB_TIMEOUT_SEC", "soon"),
    ("SUPERVISOR_SETUP_JOB_TIMEOUT_SEC", "nan"), ("SUPERVISOR_SETUP_MAX_OUTPUT_BYTES", "65535"), ("SUPERVISOR_SETUP_MAX_OUTPUT_BYTES", "1.5"),
    ("SUPERVISOR_SETUP_MAX_REPO_BYTES", "0"), ("SUPERVISOR_SETUP_MAX_MEMORY_BYTES", "1000"), ("SUPERVISOR_SETUP_MAX_MEMORY_BYTES", "-1"),
    ("SUPERVISOR_SETUP_MAX_QUEUED", "0"), ("SUPERVISOR_SETUP_MAX_QUEUED", "1001"),
])
def test_out_of_range_settings_are_rejected_by_name(name, value):
    with pytest.raises(ValueError) as caught:
        JobLimits.from_env({name: value})
    assert str(caught.value) == name  # the name, never the value


def test_worker_refuses_to_start_with_a_bad_limit_and_does_not_log_the_value(caplog):
    env = {"SUPERVISOR_POSTGRES_DSN": "unused", "SUPERVISOR_SETUP_ROOT": "/unused", "SUPERVISOR_SETUP_GIT_HOSTS": "example.test",
           "SUPERVISOR_SETUP_MAX_OUTPUT_BYTES": "12345"}
    with caplog.at_level(logging.INFO, logger="setup_worker"):
        assert setup_worker.main(env) == setup_worker.EXIT_CONFIG
    assert "SUPERVISOR_SETUP_MAX_OUTPUT_BYTES" in caplog.text and "12345" not in caplog.text


def test_api_queue_cap_falls_back_to_the_default_on_a_bad_setting():
    assert setup_jobs.queue_limit({"SUPERVISOR_SETUP_MAX_QUEUED": "many"}) == 20
    assert setup_jobs.queue_limit({"SUPERVISOR_SETUP_MAX_QUEUED": "5"}) == 5


# -- evidence is a fixed word ------------------------------------------------------------------------

@pytest.mark.parametrize("failure,expected", [
    (JobLimitExceeded("timeout"), "timeout"), (JobLimitExceeded("output_limit"), "output_limit"),
    (JobLimitExceeded("size_limit"), "size_limit"),
    (setup_jobs.subprocess.CalledProcessError(128, ["git", "clone", "https://user:secret-token@example.test/x"], b"secret-output"), "execution_failed"),
])
def test_failed_job_stores_only_a_fixed_word_and_the_step_can_be_retried(schema_dsn, monkeypatch, failure, expected):
    admin, project, db = _setup(schema_dsn)

    def fail(*args):
        raise failure

    setup_jobs.patch_execute(monkeypatch, fail)
    _queue(admin, project, 2)
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is True
    assert _jobs(db, project) == [(2, "failed", {"error": expected})]
    assert "secret" not in json.dumps(admin.get(f"/api/admin/projects/{project}/jobs").json())
    assert _steps(db, project)[2] == "failed"
    setup_jobs.patch_execute(monkeypatch, lambda *a: {"ok": True})
    assert admin.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 202  # not stuck


@posix_only
def test_a_real_timeout_through_the_worker_path_leaves_no_trace_in_evidence(schema_dsn, tmp_path, monkeypatch):
    admin, project, db = _setup(schema_dsn)
    _fake_git(tmp_path, monkeypatch, "sleep 300")
    root = tmp_path / "root"
    root.mkdir()
    _queue(admin, project, 2)
    with psycopg.connect(schema_dsn) as conn:
        assert setup_jobs.reconcile_interrupted(conn) == 0
        assert setup_jobs.process_next(conn, str(root), {"example.test"}, JobLimits(timeout_sec=1), verifier_factory=portal_verifier, process_env=os.environ)[1] == "failed"
        conn.commit()
    state, evidence = db.execute("SELECT state,evidence FROM setup_jobs WHERE project_id=%s", (project,)).fetchone()
    assert (state, evidence) == ("failed", {"error": "timeout"})
    assert str(tmp_path) not in json.dumps(evidence) and not list(root.iterdir())


# -- queue bound -----------------------------------------------------------------------------------

def test_queue_cap_applies_across_projects_through_the_api(schema_dsn, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_SETUP_MAX_QUEUED", "2")
    admin, first, db = _setup(schema_dsn)
    others = [_register(admin, name)["id"] for name in ("beta", "gamma")]
    assert admin.post(f"/api/admin/projects/{first}/jobs", json={"step": 2}).status_code == 202
    assert admin.post(f"/api/admin/projects/{others[0]}/jobs", json={"step": 2}).status_code == 202
    refused = admin.post(f"/api/admin/projects/{others[1]}/jobs", json={"step": 2})
    assert refused.status_code == 429 and "retry" in refused.json()["error"]
    assert _steps(db, others[1])[2] == "pending" and not _jobs(db, others[1])  # nothing was left half-queued
    job = db.execute("SELECT id FROM setup_jobs WHERE project_id=%s", (first,)).fetchone()[0]
    assert admin.post(f"/api/admin/projects/{first}/jobs/{job}/cancel", json={}).status_code == 200  # frees a slot
    assert admin.post(f"/api/admin/projects/{others[1]}/jobs", json={"step": 2}).status_code == 202


def test_simultaneous_enqueues_never_exceed_the_cap(schema_dsn):
    admin, first, db = _setup(schema_dsn)
    projects = [first] + [_register(admin, f"p{i}")["id"] for i in range(9)]
    start = threading.Barrier(len(projects))
    results = []

    def enqueue(project):
        with psycopg.connect(schema_dsn) as conn:
            start.wait(20)
            try:
                setup_jobs.enqueue(conn, project, 2, max_queued=3)
                results.append("queued")
            except QueueFull:
                results.append("full")

    threads = [threading.Thread(target=enqueue, args=(p,)) for p in projects]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(results) == ["full"] * 7 + ["queued"] * 3
    assert db.execute("SELECT count(*) FROM setup_jobs WHERE state='queued'").fetchone()[0] == 3
    assert db.execute("SELECT count(*) FROM project_setup_steps WHERE step=2 AND state='running'").fetchone()[0] == 3


def test_a_running_job_does_not_count_against_the_queue(schema_dsn, monkeypatch):
    admin, first, db = _setup(schema_dsn)
    second = _register(admin, "beta")["id"]
    job = _queue(admin, first, 2)
    db.execute("UPDATE setup_jobs SET state='running' WHERE id=%s", (job,))
    with psycopg.connect(schema_dsn) as conn:
        setup_jobs.enqueue(conn, second, 2, max_queued=1)  # one slot: the running job holds none
