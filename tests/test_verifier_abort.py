"""FIX-001: abort() ends a running command in bounded time on every platform.

The Windows branch (`ProcessExecution._run_windows`) cannot run on Linux, so most of it is covered two ways: the shared
wait loop is tested with fake processes, and `_run_windows` itself is driven through a stand-in launcher that
uses real processes. The tests marked `windows_only` run the real Job Object and are skipped elsewhere; a skip is
not a pass.
"""
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from modules.verification.infrastructure import verifier_execution, windows_job
from tests.gitrepo import Sandbox, command
from modules.bootstrap.infrastructure.process_execution import build_process_execution
from modules.verification.application.verifier import Verifier

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows Job Object")
posix_only = pytest.mark.skipif(os.name == "nt", reason="uses process groups to stand in for a Job Object")

HEARTBEAT = "import time\nwhile True:\n    open({beat!r}, 'w').write(str(time.time()))\n    time.sleep(0.05)\n"
PARENT = ("import subprocess, sys, time\n"
          "subprocess.Popen([sys.executable, '-c', {child!r}])\n"
          "time.sleep(120)\n")


def wait_for(predicate, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def stopped(beat, quiet=1.0):
    """True when the heartbeat file stops changing: the process that wrote it is gone."""
    last = beat.read_text()
    time.sleep(quiet)
    return beat.read_text() == last


def bare():
    return Verifier("", "", "x", 5, execution_factory=build_process_execution)


class FakeProc:
    """Stands in for a Popen. `exits_after`: seconds until it exits by itself (None: only when killed)."""
    args = ["fake"]

    def __init__(self, exits_after=None, code=0, killable=True):
        self.start, self.exits_after, self.code, self.killable = time.monotonic(), exits_after, code, killable
        self.killed = False
        self.kills = 0

    def _finished(self):
        return self.killed or (self.exits_after is not None and time.monotonic() - self.start >= self.exits_after)

    def wait(self, timeout=None):
        end = time.monotonic() + (60 if timeout is None else timeout)
        while time.monotonic() < end:
            if self._finished():
                return -9 if self.killed else self.code
            time.sleep(0.01)
        raise subprocess.TimeoutExpired(self.args, timeout)

    def kill(self):
        self.kills += 1
        self.killed = self.killable


# ------------------------------------------------------------------ the shared wait loop

def test_wait_ends_promptly_after_abort_and_kills_the_tree_once():
    v, proc, tree_kills = bare(), FakeProc(), []
    threading.Timer(0.3, v.abort).start()
    started = time.monotonic()
    code = v._execution._wait(proc, 60, lambda: (tree_kills.append(1), setattr(proc, "killed", True)))
    assert time.monotonic() - started < 2, "abort must end the wait long before the 60 s timeout"
    assert code == -9 and tree_kills == [1]


def test_wait_returns_the_real_code_when_the_process_finished_before_abort_was_seen():
    v, proc, tree_kills = bare(), FakeProc(exits_after=0.0, code=0), []
    v.abort()
    assert v._execution._wait(proc, 60, lambda: tree_kills.append(1)) == 0
    assert tree_kills == [], "nothing to kill: completion won the race"


def test_wait_timeout_is_unchanged_and_does_not_use_the_abort_kill():
    v, proc, tree_kills = bare(), FakeProc(), []
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        v._execution._wait(proc, 0.5, lambda: tree_kills.append(1))
    assert 0.4 <= time.monotonic() - started < 2 and tree_kills == []


def test_wait_gives_up_in_bounded_time_on_an_unkillable_leader(monkeypatch):
    monkeypatch.setattr(verifier_execution, "_REAP_SEC", 0.2)
    v, proc = bare(), FakeProc(killable=False)
    v.abort()
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        v._execution._wait(proc, 60, lambda: None)
    assert time.monotonic() - started < 3 and proc.kills == 1


# ---------------------------------------- the Windows branch, driven through a stand-in launcher

@contextlib.contextmanager
def group_launcher(args, *, cwd, env, out):
    """Same contract as windows_job.launch (yields a process with kill_tree), with a process group as the job."""
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                            stderr=subprocess.STDOUT, start_new_session=True)

    def kill_group():
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)

    def kill_tree(grace=5.0):
        kill_group()
        return True

    proc.kill_tree = kill_tree
    try:
        yield proc
    finally:
        kill_group()  # job closed: kill-on-close
        proc.wait()


@posix_only
def test_windows_branch_abort_ends_a_running_command_and_its_descendants(tmp_path, monkeypatch):
    monkeypatch.setattr(verifier_execution, "launch_windows", group_launcher, raising=False)
    beat = tmp_path / "beat"
    script = PARENT.format(child=HEARTBEAT.format(beat=str(beat)))
    v, result = Verifier("", "", "x", 120, execution_factory=build_process_execution), {}

    def run():
        with open(tmp_path / "out", "w+b") as out:
            result["code"] = v._execution._run_windows([sys.executable, "-c", script], None, dict(os.environ), out, 120)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert wait_for(lambda: beat.exists() and beat.read_text())
    first = beat.read_text()
    assert wait_for(lambda: beat.read_text() != first), "the grandchild must really be running"

    started = time.monotonic()
    v.abort()
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - started < 5, "abort must not wait for the 120 s timeout"
    assert result["code"] != 0
    assert stopped(beat), "the grandchild is still running after the abort"


@posix_only
def test_windows_branch_timeout_still_kills_the_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(verifier_execution, "launch_windows", group_launcher, raising=False)
    beat = tmp_path / "beat"
    script = PARENT.format(child=HEARTBEAT.format(beat=str(beat)))
    v = Verifier("", "", "x", 1, execution_factory=build_process_execution)
    with open(tmp_path / "out", "w+b") as out, pytest.raises(subprocess.TimeoutExpired):
        v._execution._run_windows([sys.executable, "-c", script], None, dict(os.environ), out, 1)
    assert stopped(beat)


# ----------------------------------------------------- the whole verification (real Git, any platform)

def _slow_verifier(tmp_path, *, timeout=120):
    sb = Sandbox(tmp_path)
    beat = tmp_path / "beat"
    sha = sb.commit({"t.py": HEARTBEAT.format(beat=str(beat))})
    return sb, beat, sha, Verifier(sb.repo, "", command(sys.executable, "t.py"), timeout, work_root=sb.work_root,
                                   execution_factory=build_process_execution)


def test_abort_during_a_run_returns_aborted_cleans_the_worktree_and_stops_the_command(tmp_path):
    sb, beat, sha, v = _slow_verifier(tmp_path)
    result = {}
    thread = threading.Thread(target=lambda: result.update(r=v.verify(sha)), daemon=True)
    thread.start()
    assert wait_for(lambda: beat.exists() and beat.read_text())
    first = beat.read_text()
    assert wait_for(lambda: beat.read_text() != first), "the command must really be running"

    started = time.monotonic()
    v.abort()
    thread.join(30)
    assert not thread.is_alive() and time.monotonic() - started < 10, "the run must end long before its 120 s timeout"
    r = result["r"]
    assert r.status == "error" and r.phase == "internal" and r.diagnostic_code == "verification_aborted"
    assert stopped(beat), "the verification command is still running"
    assert os.listdir(sb.work_root) == [], "the temporary worktree directory must be removed"
    assert len(sb.worktrees()) == 1, "Git must not keep a registration for the removed worktree"


@pytest.mark.parametrize("script", ["print('ok')\n", "raise SystemExit(3)\n"], ids=["finished-ok", "finished-failing"])
def test_an_abort_that_races_a_finished_command_is_never_a_pass_or_a_test_failure(tmp_path, monkeypatch, script):
    sb = Sandbox(tmp_path)
    sha = sb.commit({"t.py": script})
    v = Verifier(sb.repo, "", command(sys.executable, "t.py"), 20, work_root=sb.work_root,
                 execution_factory=build_process_execution)
    real = v._run

    def finished_then_aborted(argv, *args, **kwargs):
        outcome = real(argv, *args, **kwargs)
        if argv[0] == sys.executable:
            v.abort()
        return outcome

    monkeypatch.setattr(v, "_run", finished_then_aborted)
    r = v.verify(sha)
    assert r.status == "error" and r.diagnostic_code == "verification_aborted"
    assert os.listdir(sb.work_root) == [] and len(sb.worktrees()) == 1


def test_without_an_abort_the_same_verification_still_passes_and_fails_normally(tmp_path):
    sb = Sandbox(tmp_path)
    ok, bad = sb.commit({"t.py": "print('ok')\n"}), sb.commit({"t.py": "raise SystemExit(3)\n"})
    v = Verifier(sb.repo, "", command(sys.executable, "t.py"), 20, work_root=sb.work_root,
                 execution_factory=build_process_execution)
    assert v.verify(ok).status == "pass"
    failed = v.verify(bad)
    assert (failed.status, failed.phase, failed.exit_code) == ("fail", "test", 3)


# ----------------------------------------------------------------------------------- cleanup

def test_cleanup_waits_for_locked_files_but_only_for_a_bounded_time(tmp_path, monkeypatch):
    sb = Sandbox(tmp_path)
    v = Verifier(sb.repo, "", "x", 5, execution_factory=build_process_execution)
    monkeypatch.setattr(verifier_execution, "_RETRY_CLEANUP", True)
    monkeypatch.setattr(verifier_execution, "_CLEANUP_RETRY_SEC", 1.0)
    real, calls = verifier_execution.shutil.rmtree, []

    def locked_at_first(path, *args, **kwargs):
        calls.append(path)
        if len(calls) <= 4:  # a just-killed process still holds a file
            return None
        return real(path, *args, **kwargs)

    parent = tmp_path / "parent"
    (parent / "wt").mkdir(parents=True)
    (parent / "wt" / "f").write_text("x")
    monkeypatch.setattr(verifier_execution.shutil, "rmtree", locked_at_first)
    v._cleanup(str(parent), str(parent / "wt"))
    assert not parent.exists() and len(calls) >= 5

    calls.clear()
    stuck = tmp_path / "stuck"
    stuck.mkdir()
    monkeypatch.setattr(verifier_execution.shutil, "rmtree", lambda *a, **k: calls.append(a))  # never succeeds
    started = time.monotonic()
    v._cleanup(str(stuck), str(stuck / "wt"))
    assert time.monotonic() - started < 4, "cleanup must give up instead of hanging"


# ------------------------------------------------------------------------------ windows_job

def test_job_accounting_structure_matches_the_windows_layout():
    info = windows_job._BasicAccounting
    assert __import__("ctypes").sizeof(info) == 48  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    assert [(n, getattr(info, n).offset) for n in ("TotalPageFaultCount", "TotalProcesses", "ActiveProcesses",
                                                    "TotalTerminatedProcesses")] == [
        ("TotalPageFaultCount", 32), ("TotalProcesses", 36), ("ActiveProcesses", 40), ("TotalTerminatedProcesses", 44)]


@windows_only
def test_windows_abort_kills_the_whole_job_in_bounded_time(tmp_path):
    beat = tmp_path / "beat"
    script = PARENT.format(child=HEARTBEAT.format(beat=str(beat)))
    v, result = Verifier("", "", "x", 120, execution_factory=build_process_execution), {}
    thread = threading.Thread(target=lambda: result.update(r=v._run([sys.executable, "-c", script], None, 120, dict(os.environ))), daemon=True)
    thread.start()
    assert wait_for(lambda: beat.exists() and beat.read_text())
    first = beat.read_text()
    assert wait_for(lambda: beat.read_text() != first)
    started = time.monotonic()
    v.abort()
    thread.join(30)
    assert not thread.is_alive() and time.monotonic() - started < 10
    assert result["r"].timed_out is False
    assert stopped(beat), "a descendant survived the abort"


@windows_only
def test_windows_kill_tree_empties_the_job_and_is_safe_to_repeat(tmp_path):
    beat = tmp_path / "beat"
    script = PARENT.format(child=HEARTBEAT.format(beat=str(beat)))
    with open(tmp_path / "out", "w+b") as out:
        with windows_job.launch([sys.executable, "-c", script], cwd=None, env=dict(os.environ), out=out) as proc:
            assert wait_for(lambda: beat.exists() and beat.read_text())
            assert proc.kill_tree() is True
            assert proc.kill_tree() is True
            assert proc.wait(timeout=10) is not None
        assert proc.kill_tree() is True  # after the job is closed there is nothing left to kill
    assert stopped(beat)
