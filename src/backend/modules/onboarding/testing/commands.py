"""Controls for the current setup thread and its real subprocesses in tests."""
import os
import stat

from modules.onboarding.infrastructure import setup_jobs as _jobs

__all__ = ["set_cancel_check", "set_limits", "set_process_timers", "run_command", "fake_git"]


def set_cancel_check(check):
    _jobs._ctx.check = check


def set_limits(limits):
    _jobs._ctx.limits = limits


def set_process_timers(monkeypatch, *, grace, poll):
    monkeypatch.setattr(_jobs, "_TERM_GRACE_SEC", grace)
    monkeypatch.setattr(_jobs, "_CANCEL_POLL_SEC", poll)


def run_command(args, *, env, cwd, timeout):
    return _jobs._run_command(args, env=env, cwd=cwd, timeout=timeout)


def fake_git(tmp_path, monkeypatch, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "git"
    script.write_text("#!/bin/sh\ncase \"$*\" in\n  *clone*)\n    for last; do target=\"$last\"; done\n    mkdir -p \"$target\"\n" + body + "\n    ;;\n  *) exit 0 ;;\nesac\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    set_process_timers(monkeypatch, grace=0.5, poll=0.05)
