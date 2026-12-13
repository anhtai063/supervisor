"""Host process execution, isolation, Git credentials and pytest diagnostics."""
from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import tempfile
import time
from typing import Optional

from modules.verification.application.execution import CommandResult, OUTPUT_TAIL_BYTES, log_diagnostic
from modules.verification.infrastructure.isolated_executor import (
    CgroupRun, ExecutionPolicy, FetchIdentity, Scope, explicit_environment, fetch_environment, posix_limits, wrap_command,
)
from modules.verification.infrastructure.pytest_diagnostics import (
    failure_details,
    prepare as prepare_pytest_report,
)

if os.name == "nt":
    from modules.verification.infrastructure.windows_job import launch as launch_windows

_MAX_TASKS_BYTES = 1_000_000
_CLEANUP_RETRY_SEC = 3.0  # Windows: files of a just-killed process stay locked for a moment
_RETRY_CLEANUP = os.name == "nt"
_POLL_SEC = 0.2          # how often a running command looks at the abort flag
_REAP_SEC = 10.0         # how long a killed command is given to be reaped
_SERVICE_ENV_NAMES = frozenset({"LLM_KEY", "NOTIFY_URL", "TEST_PROJECT_REGISTRY_POSTGRES_DSN"})


def _subprocess_environment(source) -> dict[str, str]:
    # Server configuration must not activate Supervisor services inside a repository command.
    return {
        key: value for key, value in source.items()
        if not key.upper().startswith("SUPERVISOR_") and key.upper() not in _SERVICE_ENV_NAMES
    }


class ProcessExecution:
    def __init__(self, aborted, cancelled, *, process_env):
        self._process_env = process_env
        self._aborted = aborted
        self.cancelled = cancelled

    @staticmethod
    def allocate_worktree(work_root: str | None) -> tuple[str, str]:
        parent = tempfile.mkdtemp(prefix="supervisor-wt-", dir=work_root)
        return parent, os.path.join(parent, "wt")

    @staticmethod
    def prepare_export(wt: str) -> tuple[str, str]:
        index = os.path.join(os.path.dirname(wt), "export.index")
        os.mkdir(wt, 0o700)
        return index, wt + os.sep

    @staticmethod
    def finish_export(wt: str, index: str) -> bool:
        try:
            os.remove(index)
        except OSError:
            pass
        # Git refuses to track .git. Fail closed anyway.
        return not os.path.lexists(os.path.join(wt, ".git"))

    @staticmethod
    def needs_tasks_link_check(wt: str) -> bool:
        return os.name == "nt" and not os.path.islink(os.path.join(wt, "TASKS.md"))

    @staticmethod
    def worktree_exists(wt: str) -> bool:
        return os.path.lexists(wt)

    @staticmethod
    def read_tasks(wt: str) -> Optional[str]:
        path = os.path.join(wt, "TASKS.md")
        real, base = os.path.realpath(path), os.path.realpath(wt)
        # chặn symlink trỏ ra ngoài worktree
        if not real.startswith(base + os.sep) or not os.path.isfile(real):
            return None
        if os.path.getsize(real) > _MAX_TASKS_BYTES:
            return None
        with open(real, encoding="utf-8", errors="replace") as f:
            return f.read()

    @staticmethod
    def remove_worktree_directory(parent: str) -> None:
        shutil.rmtree(parent, ignore_errors=True)
        if os.path.exists(parent):  # file chỉ đọc do build tạo ra
            for root, dirs, files in os.walk(parent):
                for name in dirs + files:
                    try:
                        os.chmod(os.path.join(root, name), 0o700)
                    except OSError:
                        pass
            shutil.rmtree(parent, ignore_errors=True)
        if os.path.exists(parent) and _RETRY_CLEANUP:
            # A process killed a moment ago may still hold files; wait for the handles to go, bounded.
            end = time.monotonic() + _CLEANUP_RETRY_SEC
            while os.path.exists(parent) and time.monotonic() < end:
                time.sleep(0.1)
                shutil.rmtree(parent, ignore_errors=True)

    prepare_pytest_report = staticmethod(prepare_pytest_report)
    wrap_command = staticmethod(wrap_command)

    def failure_details(self, report, exit_code, timed_out, tracked_path):
        return failure_details(report, exit_code, timed_out, tracked_path, process_env=self._process_env)

    def worktree_environment(self, policy: ExecutionPolicy | None, wt: str, tool_paths: tuple[str, ...]):
        scope = None
        if policy is None:  # commands without an isolation policy keep repository-defined environment settings
            env = _subprocess_environment(self._process_env)
            scratch = os.path.join(os.path.dirname(wt), "scratch")
        else:
            scratch = os.path.join(os.path.dirname(wt), "scratch")
            os.makedirs(scratch, mode=0o700, exist_ok=True)
            env = explicit_environment(policy, scratch, self._process_env)
            if tool_paths:
                env["PATH"] = os.pathsep.join((*tool_paths, env.get("PATH", os.defpath)))
            scope = Scope(wt, scratch, os.path.join(os.path.dirname(wt), "root"))
        return env, scratch, scope

    def git_environment(self, args, extra_env, portal_fetch_env, fetch_identity: FetchIdentity | None):
        env = _subprocess_environment(self._process_env)
        env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
        if portal_fetch_env is not None:
            names = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG"}
            env = {key: value for key, value in env.items() if key.upper() in names}
            env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_NOSYSTEM="1",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="https")
            auth = portal_fetch_env() if args and args[0] in ("fetch", "ls-remote") else {}
            index = int(auth.get("GIT_CONFIG_COUNT", "0"))
            env.update(auth)
            env.update({"GIT_CONFIG_COUNT": str(index + 2),
                        f"GIT_CONFIG_KEY_{index}": "http.followRedirects",
                        f"GIT_CONFIG_VALUE_{index}": "false",
                        f"GIT_CONFIG_KEY_{index+1}": "credential.helper",
                        f"GIT_CONFIG_VALUE_{index+1}": ""})
        if fetch_identity is not None and args and args[0] in ("fetch", "ls-remote"):
            env.update(fetch_environment(fetch_identity))  # network commands only
        if extra_env:
            env.update(extra_env)
        return env

    def run(self, args: list[str], cwd: Optional[str], timeout: float, env: dict, *,
             policy: ExecutionPolicy | None, untrusted: bool = False) -> CommandResult:
        """Chạy args (không shell), gộp stdout+stderr vào file tạm, chỉ đọc phần đuôi."""
        # After abort() only untrusted commands and network fetches are refused; local git
        # housekeeping (worktree remove/prune) must still run so nothing is left behind.
        if self._aborted.is_set() and (untrusted or "fetch" in args[:5] or "ls-remote" in args[:5]):
            return CommandResult(127, "", False)
        with tempfile.TemporaryFile() as out:
            timed_out = False
            cgroup = None
            try:
                if os.name == "nt":
                    code = self._run_windows(args, cwd, env, out, timeout)
                else:
                    if untrusted and policy is not None and policy.uses_cgroup:
                        cgroup = CgroupRun(policy)  # limits exist before the command does; failure = not run
                    limits = posix_limits(policy, timeout, cgroup) if untrusted and policy else None
                    with subprocess.Popen(
                        args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                        stdout=out, stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=limits,
                    ) as proc:
                        try:
                            code = self._wait(proc, timeout, lambda: self._kill_group(proc))
                        except subprocess.TimeoutExpired:
                            self._kill_group(proc)
                            raise
                        finally:
                            if untrusted and policy is not None:
                                # Descendants must not outlive the command, even after a normal exit.
                                self._kill_group(proc)
            except OSError:
                return CommandResult(127, "", False)
            except subprocess.TimeoutExpired:
                timed_out = True
                code = None
            except subprocess.SubprocessError:  # the child could not apply its limits (e.g. join the cgroup)
                return CommandResult(127, "", False)
            finally:
                if cgroup is not None and not cgroup.close():
                    log_diagnostic(logging.WARNING, "cgroup_remove_failed", "internal")
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - OUTPUT_TAIL_BYTES))
            text = out.read().decode("utf-8", errors="replace")
            if size > OUTPUT_TAIL_BYTES:
                text = text.split("\n", 1)[-1]  # bỏ dòng đầu có thể bị cắt dở
            return CommandResult(code, text, timed_out, size > OUTPUT_TAIL_BYTES)

    def _run_windows(self, args: list[str], cwd: Optional[str], env: dict, out, timeout: float) -> int:
        """Run args inside a kill-on-close Job Object; abort() and the timeout end the whole process tree."""
        with launch_windows(args, cwd=cwd, env=env, out=out) as proc:
            # Leaving the block (normally, on timeout or on abort) closes the job, which kills any leftover.
            return self._wait(proc, timeout, proc.kill_tree)

    @staticmethod
    def _kill_group(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def _wait(self, proc, timeout: float, kill) -> int:
        """proc.wait(timeout) that also ends early after abort(): `kill` must end the whole process tree.

        Same on every platform. The abort flag is looked at every _POLL_SEC, so a running command stops within
        about that long plus the time to kill it. Completion and abort race: if the process has already exited
        when the flag is seen, `kill` only sweeps leftovers and the real exit code is returned; the caller then
        discards the result because the verifier is aborted (see _run_in_worktree). The timeout is unchanged.
        """
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(proc.args, timeout)
            try:
                return proc.wait(timeout=min(_POLL_SEC, remaining))
            except subprocess.TimeoutExpired:
                if self.cancelled is not None and self.cancelled():
                    self._aborted.set()
                if self._aborted.is_set():
                    kill()
                    try:
                        return proc.wait(timeout=_REAP_SEC)
                    except subprocess.TimeoutExpired:
                        proc.kill()  # the leader itself did not go; this is bounded too
                        return proc.wait(timeout=_REAP_SEC)
