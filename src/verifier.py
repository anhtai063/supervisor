"""Verifier: kiểm chứng một commit bằng build/test thật trong worktree sạch.

Chỉ chạy BUILD_CMD và TEST_CMD từ cấu hình dưới dạng argv, cộng
vài lệnh git cố định. Không bao giờ tin test_output do Codex gửi.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from typing import Optional
from uuid import uuid4

from command_args import split_command
from isolated_executor import (CgroupRun, ExecutionPolicy, FetchIdentity, Scope, explicit_environment, fetch_environment,
                               posix_limits, wrap_command)
from pytest_diagnostics import failure_details, prepare as prepare_pytest_report
from task_manifest import FULL_OID, ManifestError, TaskManifest, TaskSelection, WorkflowTask, parse_manifest, parse_markers

if os.name == "nt":
    from windows_job import launch as launch_windows

log = logging.getLogger("supervisor.verifier")

COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")  # dùng fullmatch (tránh $ khớp trước '\n')
SIGNATURE_LINES = 15
_TAIL_BYTES = 256 * 1024
_MAX_TASKS_BYTES = 1_000_000
GIT_TIMEOUT_SEC = 120
_POLL_SEC = 0.2          # how often a running command looks at the abort flag
_REAP_SEC = 10.0         # how long a killed command is given to be reaped
_CLEANUP_RETRY_SEC = 3.0  # Windows: files of a just-killed process stay locked for a moment
_RETRY_CLEANUP = os.name == "nt"
_SERVICE_ENV_NAMES = frozenset({"LLM_KEY", "NOTIFY_URL", "TEST_PROJECT_REGISTRY_POSTGRES_DSN"})


def _subprocess_environment() -> dict[str, str]:
    # Server configuration must not activate Supervisor services inside a repository command.
    return {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith("SUPERVISOR_") and key.upper() not in _SERVICE_ENV_NAMES
    }


@dataclass
class VerifyResult:
    status: str                       # "pass" | "fail" | "error"
    phase: Optional[str] = None       # "build" | "test" | "commit" | "git" | "tasks" | "config" | "internal"
    exit_code: Optional[int] = None
    timed_out: bool = False
    log_tail: str = ""
    signature: Optional[str] = None
    duration_sec: float = 0.0
    resolved_commit: Optional[str] = None
    tasks_md: Optional[str] = None    # nội dung TASKS.md tại commit (chỉ khi pass)
    diagnostic_code: Optional[str] = None
    test_details: dict | None = None

    def diagnostic(self) -> dict:
        phases = {"build", "test", "commit", "git", "tasks", "config", "internal"}
        codes = {"commit_invalid", "test_command_missing", "command_invalid", "git_resolve_failed",
                 "git_worktree_add_failed", "git_remote_mismatch", "git_branch_invalid",
                 "git_commit_outside_branch", "git_fetch_failed", "tasks_unavailable", "verifier_internal_error",
                 "build_failed", "test_failed", "build_timeout", "test_timeout", "isolation_unavailable",
                 "git_export_failed"}
        return {
            "status": self.status if self.status in {"pass", "fail", "error"} else "error",
            "phase": self.phase if self.phase in phases else None,
            "exit_code": self.exit_code if type(self.exit_code) is int else None,
            "timed_out": self.timed_out is True,
            "code": self.diagnostic_code if self.diagnostic_code in codes else None,
        }

    def report_diagnostic(self, safe_text=None) -> dict | None:
        if self.test_details is None or self.resolved_commit is None:
            return None
        details = self.test_details
        if safe_text is not None:
            details = {**details, "failures": [
                item for item in details["failures"] if all(safe_text(arg) for arg in item["rerun_argv"])
            ]}
        return {**self.diagnostic(), "commit": self.resolved_commit, "cwd": ".", **details}


@dataclass
class _Run:
    exit_code: Optional[int]
    text: str
    timed_out: bool
    truncated: bool = False


def _diagnostic(level: int, code: str, phase: str, *, exit_code: int | None = None,
                timed_out: bool = False) -> None:
    log.log(level, "%s phase=%s exit_code=%s timed_out=%s", code, phase, exit_code, timed_out,
            extra={"diagnostic_code": code, "verifier_phase": phase,
                   "exit_code": exit_code, "timed_out": timed_out})


# ---------------------------------------------------------------- chữ ký lỗi
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TS_ISO = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_TIME = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\b")
_DURATION = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|secs?|seconds|min|minutes)\b", re.I)
_WIN_PATH = re.compile(r"\b[A-Za-z]:\\[^\s'\"]+")
_ABS_PATH = re.compile(r"(?<![\w.:/-])/(?:[\w.\-+@~=,]+/)*[\w.\-+@~=,]+")
_LINE_WORD = re.compile(r"\bline \d+", re.I)
_COLON_NUM = re.compile(r":\d+")
_HEX = re.compile(r"0x[0-9a-fA-F]+")


def normalize_line(line: str) -> str:
    """Bỏ phần dao động giữa các lần chạy: timestamp (kể cả thời lượng), đường dẫn tuyệt đối, số dòng."""
    line = _ANSI.sub("", line)
    line = _TS_ISO.sub("<ts>", line)
    line = _TIME.sub("<ts>", line)
    line = _DURATION.sub("<t>", line)
    line = _WIN_PATH.sub("<path>", line)
    line = _ABS_PATH.sub("<path>", line)
    line = _LINE_WORD.sub("line <n>", line)
    line = _COLON_NUM.sub(":<n>", line)
    line = _HEX.sub("0x<h>", line)
    return " ".join(line.split())


def error_signature(text: str) -> str:
    """sha1 của 15 dòng cuối (không rỗng) sau chuẩn hóa."""
    lines = [normalize_line(l) for l in text.splitlines()]
    lines = [l for l in lines if l][-SIGNATURE_LINES:]
    return hashlib.sha1("\n".join(lines).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ Verifier
class Verifier:
    def __init__(
        self,
        repo_path: str,
        build_cmd: str,
        test_cmd: str,
        timeout_sec: int,
        work_root: Optional[str] = None,
        *, expected_remote: str | None = None, expected_branch: str | None = None,
        policy: ExecutionPolicy | None = None, fetch_identity: FetchIdentity | None = None,
        portal_fetch_env=None, tool_paths: tuple[str, ...] = (), profile_key: str | None = None, cancelled=None,
        preflight: bool = False,
    ):
        self.repo_path = repo_path
        self.build_cmd = build_cmd
        self.test_cmd = test_cmd
        self.timeout_sec = timeout_sec
        self.work_root = work_root
        self.expected_remote = expected_remote
        self.expected_branch = expected_branch
        self.policy = policy
        self.fetch_identity = fetch_identity
        self.portal_fetch_env = portal_fetch_env
        self.tool_paths = tool_paths
        self.profile_key = profile_key
        self.cancelled = cancelled
        self._preflight = preflight
        self._lock = threading.Lock()  # mỗi lúc chỉ một lượt verify
        self._aborted = threading.Event()  # set once: runtime lost ownership, fail closed

    def _coverage_git(self, args: list[str], error: str) -> str:
        result = self._git(args)
        if result.exit_code != 0 or result.timed_out or result.truncated:
            raise ManifestError(error)
        return result.text.rstrip("\r\n")

    def _coverage_blob(self, sha: str, name: str) -> str | None:
        entry = self._coverage_git(["ls-tree", sha, "--", name], "cannot resolve coverage blob")
        if not entry:
            return None
        match = re.fullmatch(r"100(?:644|755) blob ([0-9a-f]{40})\t" + re.escape(name), entry)
        if match is None:
            raise ManifestError("coverage file must be a regular Git blob")
        oid = match[1]
        size = self._coverage_git(["cat-file", "-s", oid], "cannot read coverage blob size")
        if not size.isascii() or not size.isdecimal() or int(size) >= _TAIL_BYTES:
            raise ManifestError("coverage blob exceeds size limit")
        content = self._coverage_git(["cat-file", "blob", oid], "cannot read coverage blob")
        if "\ufffd" in content:
            raise ManifestError("coverage blob is not valid UTF-8")
        return content

    def coverage_snapshot(self, manifest: TaskManifest, sha: str) -> frozenset[tuple[str, int]]:
        if not FULL_OID.fullmatch(sha):
            raise ManifestError("coverage requires a full lowercase commit SHA")
        resolved = self._coverage_git(["rev-parse", "--verify", f"{sha}^{{commit}}"], "coverage commit unavailable")
        if resolved != sha:
            raise ManifestError("coverage requires a canonical commit SHA")
        self._coverage_git(["merge-base", "--is-ancestor", manifest.baseline, sha],
                           "commit is outside the approved baseline")
        merges = self._coverage_git(["rev-list", "--count", "--merges", f"{manifest.baseline}..{sha}"],
                                    "cannot verify linear coverage history")
        if merges != "0":
            raise ManifestError("coverage requires linear history")
        spec = self._coverage_blob(sha, "TASK_MANIFEST.md")
        if spec is None or parse_manifest(spec).digest != manifest.digest:
            raise ManifestError("committed manifest does not match the approved revision")
        markers = self._coverage_blob(sha, "TASK_COMPLETIONS.md")
        return frozenset() if markers is None else parse_markers(markers)

    def validate_task_commit(self, manifest: TaskManifest, selection: TaskSelection, sha: str) -> WorkflowTask:
        if selection.manifest_revision != manifest.revision:
            raise ManifestError("task report uses the wrong manifest revision")
        task = next((item for item in manifest.tasks if item.task_id == selection.task_id), None)
        if task is None:
            raise ManifestError("task is outside the approved manifest")
        if not FULL_OID.fullmatch(sha) or sha == manifest.baseline:
            raise ManifestError("task report requires a full commit SHA after the baseline")
        self._git(["fetch", "--quiet"])
        markers = self.coverage_snapshot(manifest, sha)
        parent = self._coverage_git(["rev-parse", "--verify", f"{sha}^"], "task commit has no parent")
        if not FULL_OID.fullmatch(parent):
            raise ManifestError("invalid task commit parent")
        previous_blob = self._coverage_blob(parent, "TASK_COMPLETIONS.md")
        previous = frozenset() if previous_blob is None else parse_markers(previous_blob)
        if previous - markers or markers - previous != {(task.task_id, task.revision)}:
            raise ManifestError("commit must introduce exactly one direct marker for the selected task")
        return task

    def coverage_profile(self) -> str:
        settings = ["direct-marker-v1", self.build_cmd, self.test_cmd, self.timeout_sec]
        if self.expected_remote is not None or self.expected_branch is not None:
            settings.extend([self.expected_remote, self.expected_branch])
        if self.profile_key is not None:
            settings.append(self.profile_key)
        return hashlib.sha256(json.dumps(settings, separators=(",", ":")).encode()).hexdigest()

    def execution_policy_fingerprint(self) -> str:
        """Fingerprint the execution profile using the persisted preflight format."""
        policy = asdict(self.policy) if self.policy is not None else None
        values = (self.coverage_profile(), policy, self.tool_paths)
        return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()

    def managed_coverage_profile(self) -> str:
        return "managed-coverage-v2:" + self.execution_policy_fingerprint()

    def marker_on_lineage(self, commit: str, candidate: str, marker: tuple[str, int]) -> bool:
        if not FULL_OID.fullmatch(commit) or not FULL_OID.fullmatch(candidate):
            raise ManifestError("invalid evidence commit SHA")
        ancestry = self._git(["merge-base", "--is-ancestor", commit, candidate])
        if ancestry.exit_code == 1 and not ancestry.timed_out:
            return False
        if ancestry.exit_code != 0 or ancestry.timed_out:
            raise ManifestError("cannot verify evidence lineage")
        changes = self._coverage_git(
            ["log", "--format=%H", f"{commit}..{candidate}", "--", "TASK_COMPLETIONS.md"],
            "cannot verify completion marker continuity",
        )
        for sha in changes.splitlines():
            if not FULL_OID.fullmatch(sha):
                raise ManifestError("invalid completion marker history")
            blob = self._coverage_blob(sha, "TASK_COMPLETIONS.md")
            if blob is None or marker not in parse_markers(blob):
                return False
        return True

    def abort(self) -> None:
        """Permanently stop this verifier: kill the running command's process group, refuse new work.

        Used when the managed runtime loses ownership. Safe from any thread; there is no undo.
        """
        self._aborted.set()

    def for_preflight(self, branch: str, *, cancelled=None) -> Verifier:
        """Use the configured remote and tools with fresh cancellation and scratch state."""
        return Verifier(
            self.repo_path, self.build_cmd, self.test_cmd, self.timeout_sec, self.work_root,
            expected_remote=self.expected_remote, expected_branch=branch, policy=self.policy,
            fetch_identity=self.fetch_identity, portal_fetch_env=self.portal_fetch_env,
            tool_paths=self.tool_paths, profile_key=self.profile_key, cancelled=cancelled,
            preflight=True,
        )

    def verify(self, commit: str) -> VerifyResult:
        """Không bao giờ ném ngoại lệ: mọi lỗi thành VerifyResult(status="error")."""
        if self._aborted.is_set():
            return self._error("internal", "verification_aborted")
        with self._lock:
            t0 = time.monotonic()
            try:
                result = self._verify_unlocked(commit)
            except Exception:  # noqa: BLE001 - biên an toàn cuối cùng
                _diagnostic(logging.ERROR, "verifier_internal_error", "internal")
                result = self._error("internal", "verifier_internal_error")
            result.duration_sec = round(time.monotonic() - t0, 2)
            return result

    # -- các bước
    def _verify_unlocked(self, commit: str) -> VerifyResult:
        if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
            return self._error("commit", "commit_invalid")
        if not self.test_cmd.strip():
            return self._error("config", "test_command_missing")

        if self.expected_remote is not None:
            remote = self._git(["remote", "get-url", "origin"])
            if remote.exit_code != 0 or remote.timed_out or remote.text.strip() != self.expected_remote:
                return self._error("git", "git_remote_mismatch")
        if self.expected_branch is not None:
            if not FULL_OID.fullmatch(commit):
                return self._error("commit", "commit_invalid")
            branch = self._git(["check-ref-format", "--branch", self.expected_branch])
            if branch.exit_code != 0 or branch.timed_out or branch.text.strip() != self.expected_branch:
                return self._error("git", "git_branch_invalid")
            ref = "refs/heads/" + self.expected_branch
            if self._preflight:
                target = f"refs/supervisor/preflight/{uuid4().hex}"
                options = ["--no-write-fetch-head", "--refmap=", "--no-tags", "--no-auto-gc"]
            else:
                target = "refs/remotes/origin/" + self.expected_branch
                options = []
            try:
                fetched = self._git(["fetch", "--quiet", *options, "origin", "+" + ref + ":" + target])
                if fetched.exit_code != 0 or fetched.timed_out:
                    return self._error("git", "git_fetch_failed", run=fetched)
                ancestry = self._git(["merge-base", "--is-ancestor", commit, target])
                if ancestry.exit_code != 0 or ancestry.timed_out:
                    return self._error("git", "git_commit_outside_branch", run=ancestry)
            finally:
                if self._preflight:
                    self._git(["update-ref", "-d", target])
        # git fetch: lỗi không chặn nếu commit đã có sẵn trong repo
        if self.expected_branch is None:
            fetch = self._git(["fetch", "--quiet"])
            if fetch.exit_code != 0:
                _diagnostic(logging.WARNING, "git_fetch_failed", "git",
                            exit_code=fetch.exit_code, timed_out=fetch.timed_out)

        rp = self._git(["rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"])
        sha = rp.text.strip()
        if rp.exit_code != 0 or rp.timed_out or not re.fullmatch(r"[0-9a-f]{40}", sha):
            return self._error("git", "git_resolve_failed", run=rp, requested_commit=commit)

        # Allocate only after all Git preflight checks have succeeded.
        parent = tempfile.mkdtemp(prefix="supervisor-wt-", dir=self.work_root)
        wt = os.path.join(parent, "wt")
        try:
            return self._run_in_worktree(sha, wt)
        finally:
            self._cleanup(parent, wt)

    def _export_tree(self, sha: str, wt: str) -> VerifyResult | None:
        """Write the commit's files to wt without a `.git` entry. None on success, else the error result.

        Uses a throwaway index outside wt, so the trusted clone's index, HEAD and worktree list are untouched
        and nothing in wt points back to the clone.
        """
        index = os.path.join(os.path.dirname(wt), "export.index")
        extra = {"GIT_INDEX_FILE": index, "GIT_WORK_TREE": wt}
        try:
            os.mkdir(wt, 0o700)
        except OSError:
            return self._error("git", "git_export_failed")
        for args in (["read-tree", sha],
                     ["checkout-index", "--all", "--prefix", wt + os.sep]):
            step = self._git(args, extra)
            if step.exit_code != 0 or step.timed_out:
                return self._error("git", "git_export_failed", run=step)
        try:
            os.remove(index)
        except OSError:
            pass
        if os.path.lexists(os.path.join(wt, ".git")):  # Git refuses to track it; fail closed anyway
            return self._error("git", "git_export_failed")
        return None

    def _run_in_worktree(self, sha: str, wt: str) -> VerifyResult:
        if self.policy is not None and self.policy.export_tree:
            failed = self._export_tree(sha, wt)
            if failed is not None:
                return failed
        else:
            add = self._git(["worktree", "add", "--detach", wt, sha])
            if add.exit_code != 0 or add.timed_out:
                return self._error("git", "git_worktree_add_failed", run=add)

        # Snapshot task input before executing repository programs. Their
        # stdout, stderr or file writes cannot become task instructions.
        tasks = None if self._preflight else self._read_committed_tasks(sha, wt)

        if self.policy is None:  # legacy commands keep repository-defined environment settings
            env = _subprocess_environment()
            scratch = os.path.join(os.path.dirname(wt), "scratch")
        else:
            scratch = os.path.join(os.path.dirname(wt), "scratch")
            os.makedirs(scratch, mode=0o700, exist_ok=True)
            env = explicit_environment(self.policy, scratch)
            if self.tool_paths:
                env["PATH"] = os.pathsep.join((*self.tool_paths, env.get("PATH", os.defpath)))
            scope = Scope(wt, scratch, os.path.join(os.path.dirname(wt), "root"))
        for phase, cmd in (("build", self.build_cmd), ("test", self.test_cmd)):
            if not cmd:
                continue
            try:
                args = split_command(cmd)
            except ValueError:
                return self._error("config", "command_invalid")
            if not args:
                return self._error("config", "command_invalid")
            report = prepare_pytest_report(args, env, scratch) if phase == "test" and not self._preflight else None
            if self.policy is None:
                run = self._run(args, wt, self.timeout_sec, env)
            else:
                wrapped = wrap_command(args, self.policy, scope, env)
                if wrapped is None:
                    return self._error("config", "isolation_unavailable", sha)
                run = self._run(wrapped, wt, self.timeout_sec, env, untrusted=True)
            if self._aborted.is_set():
                # An abort wins over any outcome, including a command that finished at the same moment:
                # never a pass, and not a test failure either (it was refused or killed, not judged).
                return self._error("internal", "verification_aborted", sha)
            if run.timed_out or run.exit_code != 0:
                code = f"{phase}_timeout" if run.timed_out else f"{phase}_failed"
                # Keep the historical repeat signature without disclosing its input.
                signature_input = run.text
                if run.timed_out:
                    signature_input += f"\n[verifier] bước {phase} vượt quá {self.timeout_sec}s, đã bị dừng"
                details = None
                if phase == "test" and not self._preflight:
                    details = failure_details(
                        report, run.exit_code, run.timed_out,
                        lambda path, directory: self._tracked_report_path(sha, path, directory),
                    )
                    details["profile"] = self.coverage_profile()
                return VerifyResult(
                    status="fail", phase=phase, exit_code=run.exit_code, timed_out=run.timed_out,
                    signature=error_signature(signature_input), resolved_commit=sha,
                    diagnostic_code=code, test_details=details,
                )
        if tasks is None and not self._preflight:
            return self._error("tasks", "tasks_unavailable", sha)
        return VerifyResult(status="pass", phase="test", exit_code=0, resolved_commit=sha, tasks_md=tasks)

    def _tracked_report_path(self, sha: str, path: str, directory: bool) -> bool:
        entry = self._git(["ls-tree", "-z", "--full-tree", sha, "--", ":(literal)" + path])
        if entry.exit_code != 0 or entry.timed_out or entry.truncated:
            return False
        match = re.fullmatch(r"(100644 blob|100755 blob|040000 tree) [0-9a-f]{40}\t(.+)\x00", entry.text)
        return bool(match and match[2] == path and (directory or match[1] != "040000 tree"))

    def _read_committed_tasks(self, sha: str, wt: str) -> Optional[str]:
        if os.name == "nt" and not os.path.islink(os.path.join(wt, "TASKS.md")):
            # Git without core.symlinks checks out link targets as plain text.
            entry = self._git(["ls-tree", sha, "--", "TASKS.md"])
            if entry.exit_code != 0 or entry.timed_out or entry.text.startswith("120000 "):
                return None
        try:
            return self._read_tasks(wt)
        except OSError:
            return None

    @staticmethod
    def _read_tasks(wt: str) -> Optional[str]:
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
    def _error(phase: str, code: str, sha: Optional[str] = None, *,
               run: _Run | None = None, requested_commit: str | None = None) -> VerifyResult:
        signature_input = code
        if requested_commit is not None and COMMIT_RE.fullmatch(requested_commit):
            signature_input = f"{code}\n{requested_commit}"
        return VerifyResult(
            status="error", phase=phase, diagnostic_code=code,
            signature=error_signature(signature_input), resolved_commit=sha,
            exit_code=run.exit_code if run else None, timed_out=run.timed_out if run else False,
        )

    # -- chạy tiến trình
    def _git(self, args: list[str], extra_env: dict[str, str] | None = None) -> _Run:
        env = _subprocess_environment()
        env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
        if self.portal_fetch_env is not None:
            names = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG"}
            env = {key: value for key, value in env.items() if key.upper() in names}
            env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_NOSYSTEM="1",
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="https")
            auth = self.portal_fetch_env() if args and args[0] in ("fetch", "ls-remote") else {}
            index = int(auth.get("GIT_CONFIG_COUNT", "0"))
            env.update(auth)
            env.update({"GIT_CONFIG_COUNT": str(index + 2),
                        f"GIT_CONFIG_KEY_{index}": "http.followRedirects",
                        f"GIT_CONFIG_VALUE_{index}": "false",
                        f"GIT_CONFIG_KEY_{index+1}": "credential.helper",
                        f"GIT_CONFIG_VALUE_{index+1}": ""})
        if self.fetch_identity is not None and args and args[0] in ("fetch", "ls-remote"):
            env.update(fetch_environment(self.fetch_identity))  # network commands only
        if extra_env:
            env.update(extra_env)
        return self._run(["git", "-C", self.repo_path, *args], None, GIT_TIMEOUT_SEC, env)

    def _run(self, args: list[str], cwd: Optional[str], timeout: float, env: dict, *,
             untrusted: bool = False) -> _Run:
        """Chạy args (không shell), gộp stdout+stderr vào file tạm, chỉ đọc phần đuôi."""
        # After abort() only untrusted commands and network fetches are refused; local git
        # housekeeping (worktree remove/prune) must still run so nothing is left behind.
        if self._aborted.is_set() and (untrusted or "fetch" in args[:5] or "ls-remote" in args[:5]):
            return _Run(127, "", False)
        with tempfile.TemporaryFile() as out:
            timed_out = False
            cgroup = None
            try:
                if os.name == "nt":
                    code = self._run_windows(args, cwd, env, out, timeout)
                else:
                    if untrusted and self.policy is not None and self.policy.uses_cgroup:
                        cgroup = CgroupRun(self.policy)  # limits exist before the command does; failure = not run
                    limits = posix_limits(self.policy, timeout, cgroup) if untrusted and self.policy else None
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
                            if untrusted and self.policy is not None:
                                # Descendants must not outlive the command, even after a normal exit.
                                self._kill_group(proc)
            except OSError:
                return _Run(127, "", False)
            except subprocess.TimeoutExpired:
                timed_out = True
                code = None
            except subprocess.SubprocessError:  # the child could not apply its limits (e.g. join the cgroup)
                return _Run(127, "", False)
            finally:
                if cgroup is not None and not cgroup.close():
                    _diagnostic(logging.WARNING, "cgroup_remove_failed", "internal")
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - _TAIL_BYTES))
            text = out.read().decode("utf-8", errors="replace")
            if size > _TAIL_BYTES:
                text = text.split("\n", 1)[-1]  # bỏ dòng đầu có thể bị cắt dở
            return _Run(code, text, timed_out, size > _TAIL_BYTES)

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
                    self.abort()
                if self._aborted.is_set():
                    kill()
                    try:
                        return proc.wait(timeout=_REAP_SEC)
                    except subprocess.TimeoutExpired:
                        proc.kill()  # the leader itself did not go; this is bounded too
                        return proc.wait(timeout=_REAP_SEC)

    # -- dọn dẹp (luôn chạy, không ném lỗi)
    def _cleanup(self, parent: str, wt: str) -> None:
        try:
            if os.path.lexists(wt) and not (self.policy is not None and self.policy.export_tree):
                result = self._git(["worktree", "remove", "--force", wt])
                if result.exit_code != 0 or result.timed_out:
                    _diagnostic(logging.WARNING, "worktree_remove_failed", "git",
                                exit_code=result.exit_code, timed_out=result.timed_out)
        except Exception:  # noqa: BLE001
            _diagnostic(logging.ERROR, "worktree_remove_error", "git")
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
        if self._preflight:
            return
        try:
            result = self._git(["worktree", "prune"])
            if result.exit_code != 0 or result.timed_out:
                _diagnostic(logging.WARNING, "worktree_prune_failed", "git",
                            exit_code=result.exit_code, timed_out=result.timed_out)
        except Exception:  # noqa: BLE001
            _diagnostic(logging.ERROR, "worktree_prune_error", "git")
