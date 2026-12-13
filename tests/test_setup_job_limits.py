"""MP-30-03: bounds on setup jobs (time, output, clone size, resources, queue) and redacted evidence.

Process tests need POSIX (rlimits, process groups). PostgreSQL tests use one schema each.
"""
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
import json
import logging
import os
import stat
import sys
import threading
import time
from uuid import uuid4

import pytest

if os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN"):
    import psycopg

from modules.onboarding.infrastructure import setup_jobs
from modules.bootstrap.interface import setup_worker
from modules.onboarding.infrastructure.setup_jobs import JobLimitExceeded, JobLimits, QueueFull
from tests.test_management_api import ADMIN, VIEWER, _login, _register, schema_dsn  # noqa: F401
from tests.test_setup_cancel_invalidate import _queue
from tests.test_setup_jobs import HOSTS, _jobs, _setup, _steps

posix_only = pytest.mark.skipif(os.name == "nt", reason="rlimits and process groups are POSIX; Windows needs its own run")


@pytest.fixture
def limits():
    """Run commands under given limits in this thread, like process_next does."""
    def use(**kw):
        setup_jobs._ctx.limits = JobLimits(**kw)
    yield use
    setup_jobs._ctx.limits = None


def _env():
    return dict(os.environ)


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def _wait_dead(pid, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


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


# -- commands ----------------------------------------------------------------------------------------

@posix_only
def test_output_within_the_cap_is_returned_and_failures_are_still_failures(tmp_path, limits):
    limits(max_output_bytes=65536)
    assert setup_jobs._run_command(["sh", "-c", "printf hello"], env=_env(), cwd=tmp_path) == b"hello"
    with pytest.raises(setup_jobs.subprocess.CalledProcessError):
        setup_jobs._run_command(["sh", "-c", "exit 3"], env=_env(), cwd=tmp_path)


@posix_only
def test_output_over_the_cap_stops_the_command_with_a_fixed_code(tmp_path, limits):
    limits(max_output_bytes=65536)
    pid = tmp_path / "pid"
    started = time.monotonic()
    with pytest.raises(JobLimitExceeded) as caught:
        setup_jobs._run_command(["sh", "-c", f"echo $$ > {pid}; exec yes"], env=_env(), cwd=tmp_path)  # never stops by itself
    assert caught.value.code == "output_limit" and time.monotonic() - started < 15
    assert _wait_dead(int(pid.read_text())), "the endless writer was left running"


@posix_only
def test_finished_command_that_wrote_too_much_is_still_refused(tmp_path, limits):
    limits(max_output_bytes=65536)
    with pytest.raises(JobLimitExceeded) as caught:
        setup_jobs._run_command(["sh", "-c", "head -c 100000 /dev/zero"], env=_env(), cwd=tmp_path)  # exits before any poll
    assert caught.value.code == "output_limit"


@posix_only
def test_wall_clock_bound_kills_the_command_and_its_children(tmp_path, limits, monkeypatch):
    monkeypatch.setattr(setup_jobs, "_TERM_GRACE_SEC", 0.5)
    limits(timeout_sec=1)
    pids = tmp_path / "pids"
    started = time.monotonic()
    with pytest.raises(JobLimitExceeded) as caught:
        setup_jobs._run_command(["sh", "-c", f"(echo $$ > {pids}; exec sleep 300) & sleep 300"], env=_env(), cwd=tmp_path)
    assert caught.value.code == "timeout" and time.monotonic() - started < 10
    assert _wait_dead(int(pids.read_text()))


@posix_only
def test_resource_limits_are_applied_to_the_command(tmp_path, limits):
    probe = [sys.executable, "-c", "import resource as r;print(r.getrlimit(r.RLIMIT_CPU)[0],r.getrlimit(r.RLIMIT_FSIZE)[0],"
                                   "r.getrlimit(r.RLIMIT_CORE)[0],r.getrlimit(r.RLIMIT_AS)[0])"]
    limits(timeout_sec=10, max_output_bytes=100000)
    cpu, fsize, core, address = map(int, setup_jobs._run_command(probe, env=_env(), cwd=tmp_path).split())
    assert (cpu, fsize, core) == (25, 100000 + 65536, 0) and address == -1  # no memory limit unless asked for
    limits(timeout_sec=10, max_memory_bytes=512 * 1024 ** 2)
    assert int(setup_jobs._run_command(probe, env=_env(), cwd=tmp_path).split()[3]) == 512 * 1024 ** 2


@posix_only
def test_memory_limit_stops_a_memory_hog(tmp_path, limits):
    limits(timeout_sec=20, max_memory_bytes=256 * 1024 ** 2)
    with pytest.raises(setup_jobs.subprocess.CalledProcessError):
        setup_jobs._run_command([sys.executable, "-c", "bytearray(1024 * 1024 * 1024)"], env=_env(), cwd=tmp_path)


@posix_only
def test_cpu_limit_stops_a_busy_loop(tmp_path, limits):
    limits(timeout_sec=5, max_output_bytes=65536)  # CPU bound = 2 * 5 + 5 = 15 s; shrink it for the test
    real = setup_jobs._rlimits
    setup_jobs._rlimits = lambda lim, cap: real(JobLimits(timeout_sec=-1.9, max_output_bytes=65536), cap)  # 1 s of CPU
    try:
        started = time.monotonic()
        with pytest.raises(setup_jobs.subprocess.CalledProcessError):
            setup_jobs._run_command(["sh", "-c", "while :; do :; done"], env=_env(), cwd=tmp_path)
        assert time.monotonic() - started < 10
    finally:
        setup_jobs._rlimits = real


# -- clone size ------------------------------------------------------------------------------------

def _fake_git(tmp_path, monkeypatch, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "git"
    script.write_text("#!/bin/sh\ncase \"$*\" in\n  *clone*)\n    for last; do target=\"$last\"; done\n    mkdir -p \"$target\"\n" + body + "\n    ;;\n  *) exit 0 ;;\nesac\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(setup_jobs, "_CANCEL_POLL_SEC", 0.05)
    monkeypatch.setattr(setup_jobs, "_TERM_GRACE_SEC", 0.5)


@posix_only
def test_a_clone_growing_past_the_size_bound_is_stopped_and_removed(tmp_path, monkeypatch, limits):
    _fake_git(tmp_path, monkeypatch, 'echo $$ > "$target/../pid"; i=0; while :; do i=$((i+1)); head -c 200000 /dev/zero > "$target/f$i"; sleep 0.1; done')
    limits(max_repo_bytes=1024 ** 2)
    root = tmp_path / "root"
    root.mkdir()
    project = uuid4()
    with pytest.raises(JobLimitExceeded) as caught:
        setup_jobs.execute(root, project, 2, "https://example.test/o/r.git", "main", HOSTS, os.environ)
    assert caught.value.code == "size_limit"
    assert not (root / str(project)).exists()  # a retry starts clean
    assert _wait_dead(int((root / "pid").read_text()))


@posix_only
def test_one_huge_file_is_cut_off_by_the_file_size_limit(tmp_path, monkeypatch, limits):
    _fake_git(tmp_path, monkeypatch, 'head -c 5000000 /dev/zero > "$target/pack"')  # far over the 1 MiB bound, written in one go
    limits(max_repo_bytes=1024 ** 2)
    root = tmp_path / "root"
    root.mkdir()
    project = uuid4()
    with pytest.raises(JobLimitExceeded) as caught:
        setup_jobs.execute(root, project, 2, "https://example.test/o/r.git", "main", HOSTS, os.environ)
    assert caught.value.code == "size_limit" and not (root / str(project)).exists()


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

    monkeypatch.setattr(setup_jobs, "execute", fail)
    _queue(admin, project, 2)
    assert setup_jobs.run_one(schema_dsn, "/unused", HOSTS, verifier_factory=portal_verifier, process_env=os.environ) is True
    assert _jobs(db, project) == [(2, "failed", {"error": expected})]
    assert "secret" not in json.dumps(admin.get(f"/api/admin/projects/{project}/jobs").json())
    assert _steps(db, project)[2] == "failed"
    monkeypatch.setattr(setup_jobs, "execute", lambda *a: {"ok": True})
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
