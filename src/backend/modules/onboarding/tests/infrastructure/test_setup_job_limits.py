"""POSIX process, output and clone limits enforced by the onboarding executor."""
import os
import sys
import time
from uuid import uuid4

import pytest

from modules.onboarding.infrastructure import setup_jobs
from modules.onboarding.infrastructure.setup_jobs import JobLimitExceeded, JobLimits
from modules.onboarding.testing.commands import fake_git as _fake_git

HOSTS = {"example.test"}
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
