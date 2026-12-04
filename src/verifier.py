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
TAIL_LINES = 40
SIGNATURE_LINES = 15
MAX_LINE_CHARS = 400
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


@dataclass
class _Run:
    exit_code: Optional[int]
    text: str
    timed_out: bool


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


def _tail(text: str, n: int = TAIL_LINES) -> str:
    lines = [l[:MAX_LINE_CHARS] for l in text.splitlines()[-n:]]
    return "\n".join(lines)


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
            except Exception as e:  # noqa: BLE001 - biên an toàn cuối cùng
                log.exception("lỗi nội bộ trong verifier")
                result = self._error("internal", f"Lỗi nội bộ của verifier: {type(e).__name__}: {e}")
            result.duration_sec = round(time.monotonic() - t0, 2)
            return result

    # -- các bước
    def _verify_unlocked(self, commit: str) -> VerifyResult:
        if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
            shown = repr(commit)[:80] if isinstance(commit, str) else type(commit).__name__
            return self._error(
                "commit", f"commit không hợp lệ: {shown} (cần 7 đến 40 ký tự hex thường)"
            )
        if not self.test_cmd:
            return self._error("config", "TEST_CMD chưa được cấu hình")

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
            log.warning("git fetch lỗi (mã %s): %s", fetch.exit_code, _tail(fetch.text, 5))

        rp = self._git(["rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"])
        sha = rp.text.strip()
        if rp.exit_code != 0 or not COMMIT_RE.fullmatch(sha):
            detail = f" (git fetch cũng lỗi: {_tail(fetch.text, 3)})" if fetch.exit_code != 0 else ""
            return self._error("git", f"không tìm thấy commit {commit} trong repo; đã push lên remote chưa?{detail}")

        add = self._git(["worktree", "add", "--detach", wt, sha])
        if add.exit_code != 0:
            return self._error("git", f"git worktree add lỗi: {_tail(add.text, 5)}")

        env = {k: v for k, v in os.environ.items() if k not in _SECRET_ENV}
        last_ok_text = ""
        for phase, cmd in (("build", self.build_cmd), ("test", self.test_cmd)):
            if not cmd:
                continue
            try:
                args = split_command(cmd)
            except ValueError as e:
                return self._error("config", f"{phase.upper()}_CMD không hợp lệ: {e}")
            if not args:
                continue
            run = self._run(args, wt, self.timeout_sec, env)
            if run.timed_out or run.exit_code != 0:
                text = run.text
                if run.timed_out:
                    text += f"\n[verifier] bước {phase} vượt quá {self.timeout_sec}s, đã bị dừng"
                return VerifyResult(
                    status="fail", phase=phase, exit_code=run.exit_code, timed_out=run.timed_out,
                    log_tail=_tail(text), signature=error_signature(text), resolved_commit=sha,
                )
            last_ok_text = run.text

        if os.name == "nt" and not os.path.islink(os.path.join(wt, "TASKS.md")):
            # Git without core.symlinks checks out link targets as plain text.
            entry = self._git(["ls-tree", sha, "--", "TASKS.md"])
            if entry.exit_code != 0 or entry.timed_out or entry.text.startswith("120000 "):
                return self._error("tasks", "Không thể kiểm chứng TASKS.md trong commit", sha)
        tasks = self._read_tasks(wt)
        if tasks is None:
            return self._error("tasks", "TASKS.md không có (hoặc không đọc được) trong commit", sha)
        return VerifyResult(
            status="pass", phase="test", exit_code=0, log_tail=_tail(last_ok_text),
            resolved_commit=sha, tasks_md=tasks,
        )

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
    def _error(phase: str, message: str, sha: Optional[str] = None) -> VerifyResult:
        return VerifyResult(
            status="error", phase=phase, log_tail=message,
            signature=error_signature(message), resolved_commit=sha,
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
            except OSError as e:
                return _Run(127, f"Không chạy được lệnh {args[0]!r}: {e}", False)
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
        log.warning("Không xác nhận được đã dừng toàn bộ cây tiến trình Windows")
        proc.kill()

    # -- dọn dẹp (luôn chạy, không ném lỗi)
    def _cleanup(self, parent: str, wt: str) -> None:
        try:
            self._git(["worktree", "remove", "--force", wt])
        except Exception:  # noqa: BLE001
            log.exception("worktree remove lỗi")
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
            self._git(["worktree", "prune"])
        except Exception:  # noqa: BLE001
            log.exception("worktree prune lỗi")
