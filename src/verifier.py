"""Verifier: kiểm chứng một commit bằng build/test thật trong worktree sạch.

Chỉ chạy BUILD_CMD và TEST_CMD từ cấu hình dưới dạng argv, cộng
vài lệnh git cố định. Không bao giờ tin test_output do Codex gửi.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Optional

from command_args import split_command

log = logging.getLogger("supervisor.verifier")

COMMIT_RE = re.compile(r"[0-9a-f]{7,40}")  # dùng fullmatch (tránh $ khớp trước '\n')
SIGNATURE_LINES = 15
_TAIL_BYTES = 256 * 1024
_MAX_TASKS_BYTES = 1_000_000
GIT_TIMEOUT_SEC = 120
# Bí mật của chính Supervisor, không cho lọt vào môi trường chạy build/test.
_SECRET_ENV = ("SUPERVISOR_TOKEN", "LLM_KEY", "NOTIFY_URL")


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

    def diagnostic(self) -> dict:
        phases = {"build", "test", "commit", "git", "tasks", "config", "internal"}
        codes = {"commit_invalid", "test_command_missing", "command_invalid", "git_resolve_failed",
                 "git_worktree_add_failed", "tasks_unavailable", "verifier_internal_error",
                 "build_failed", "test_failed", "build_timeout", "test_timeout"}
        return {
            "status": self.status if self.status in {"pass", "fail", "error"} else "error",
            "phase": self.phase if self.phase in phases else None,
            "exit_code": self.exit_code if type(self.exit_code) is int else None,
            "timed_out": self.timed_out is True,
            "code": self.diagnostic_code if self.diagnostic_code in codes else None,
        }


@dataclass
class _Run:
    exit_code: Optional[int]
    text: str
    timed_out: bool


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
    ):
        self.repo_path = repo_path
        self.build_cmd = build_cmd
        self.test_cmd = test_cmd
        self.timeout_sec = timeout_sec
        self.work_root = work_root
        self._lock = threading.Lock()  # mỗi lúc chỉ một lượt verify

    def verify(self, commit: str) -> VerifyResult:
        """Không bao giờ ném ngoại lệ: mọi lỗi thành VerifyResult(status="error")."""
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
        if not self.test_cmd:
            return self._error("config", "test_command_missing")

        parent = tempfile.mkdtemp(prefix="supervisor-wt-", dir=self.work_root)
        wt = os.path.join(parent, "wt")
        try:
            return self._run_in_worktree(commit, wt)
        finally:
            self._cleanup(parent, wt)

    def _run_in_worktree(self, commit: str, wt: str) -> VerifyResult:
        # git fetch: lỗi không chặn nếu commit đã có sẵn trong repo
        fetch = self._git(["fetch", "--quiet"])
        if fetch.exit_code != 0:
            _diagnostic(logging.WARNING, "git_fetch_failed", "git",
                        exit_code=fetch.exit_code, timed_out=fetch.timed_out)

        rp = self._git(["rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"])
        sha = rp.text.strip()
        if rp.exit_code != 0 or rp.timed_out or not re.fullmatch(r"[0-9a-f]{40}", sha):
            return self._error("git", "git_resolve_failed", run=rp, requested_commit=commit)

        add = self._git(["worktree", "add", "--detach", wt, sha])
        if add.exit_code != 0 or add.timed_out:
            return self._error("git", "git_worktree_add_failed", run=add)

        # Snapshot task input before executing repository programs. Their
        # stdout, stderr or file writes cannot become task instructions.
        tasks = self._read_committed_tasks(sha, wt)

        env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENV}
        for phase, cmd in (("build", self.build_cmd), ("test", self.test_cmd)):
            if not cmd:
                continue
            try:
                args = split_command(cmd)
            except ValueError:
                return self._error("config", "command_invalid")
            if not args:
                continue
            run = self._run(args, wt, self.timeout_sec, env)
            if run.timed_out or run.exit_code != 0:
                code = f"{phase}_timeout" if run.timed_out else f"{phase}_failed"
                # Keep the historical repeat signature without disclosing its input.
                signature_input = run.text
                if run.timed_out:
                    signature_input += f"\n[verifier] bước {phase} vượt quá {self.timeout_sec}s, đã bị dừng"
                return VerifyResult(
                    status="fail", phase=phase, exit_code=run.exit_code, timed_out=run.timed_out,
                    signature=error_signature(signature_input), resolved_commit=sha,
                    diagnostic_code=code,
                )
        if tasks is None:
            return self._error("tasks", "tasks_unavailable", sha)
        return VerifyResult(status="pass", phase="test", exit_code=0, resolved_commit=sha, tasks_md=tasks)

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
    def _git(self, args: list[str]) -> _Run:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        return self._run(["git", "-C", self.repo_path, *args], None, GIT_TIMEOUT_SEC, env)

    def _run(self, args: list[str], cwd: Optional[str], timeout: float, env: dict) -> _Run:
        """Chạy args (không shell), gộp stdout+stderr vào file tạm, chỉ đọc phần đuôi."""
        with tempfile.TemporaryFile() as out:
            try:
                proc = subprocess.Popen(
                    args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                    stdout=out, stderr=subprocess.STDOUT, shell=False,
                    start_new_session=os.name != "nt",
                )
            except OSError:
                return _Run(127, "", False)
            timed_out = False
            try:
                code: Optional[int] = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                code = None
                try:
                    if os.name == "nt":
                        self._kill_windows_tree(proc)
                    else:
                        os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - _TAIL_BYTES))
            text = out.read().decode("utf-8", errors="replace")
            if size > _TAIL_BYTES:
                text = text.split("\n", 1)[-1]  # bỏ dòng đầu có thể bị cắt dở
            return _Run(code, text, timed_out)

    @staticmethod
    def _kill_windows_tree(proc: subprocess.Popen) -> None:
        system_root = os.environ.get("SystemRoot")
        if system_root and os.path.isabs(system_root):
            taskkill = os.path.join(system_root, "System32", "taskkill.exe")
            try:
                result = subprocess.run(
                    [taskkill, "/PID", str(proc.pid), "/T", "/F"],
                    shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5, check=False,
                )
                if result.returncode == 0:
                    return
            except (OSError, subprocess.TimeoutExpired):
                pass
        _diagnostic(logging.WARNING, "windows_process_tree_stop_unconfirmed", "timeout", timed_out=True)
        proc.kill()

    # -- dọn dẹp (luôn chạy, không ném lỗi)
    def _cleanup(self, parent: str, wt: str) -> None:
        try:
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
        try:
            result = self._git(["worktree", "prune"])
            if result.exit_code != 0 or result.timed_out:
                _diagnostic(logging.WARNING, "worktree_prune_failed", "git",
                            exit_code=result.exit_code, timed_out=result.timed_out)
        except Exception:  # noqa: BLE001
            _diagnostic(logging.ERROR, "worktree_prune_error", "git")
