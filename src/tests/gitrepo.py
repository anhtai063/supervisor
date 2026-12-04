"""Sandbox git cho test: origin (bare) <- dev (nơi Codex commit/push) ; repo (clone cho Verifier)."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys

from config import Config

CHECK_PY = '''\
import os, sys, time
if len(sys.argv) > 1:                       # đánh dấu "test đã chạy"
    open(sys.argv[1], "w").write("ran")
if os.path.exists("SLEEP"):
    time.sleep(float(open("SLEEP").read() or 60))
print("running tests")
print("TOKEN=" + os.environ.get("SUPERVISOR_TOKEN", "<unset>"))
if os.path.exists("FAIL"):
    print(open("FAIL", encoding="utf-8").read().rstrip())
    sys.exit(3)
'''
BUILD_PY = '''\
import os, sys
if os.path.exists("BUILD_FAIL"):
    print("build error: " + open("BUILD_FAIL", encoding="utf-8").read().rstrip())
    sys.exit(2)
print("build ok")
'''
TASKS = "# Tasks\n- [ ] task A\n- [ ] task B\n"


def command(*args):
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def git(cwd, *args, check=True) -> str:
    p = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd, capture_output=True, text=True,
    )
    if check and p.returncode != 0:
        raise RuntimeError(f"git {args} lỗi: {p.stderr}")
    return p.stdout.strip()


class Sandbox:
    def __init__(self, root):
        self.root = str(root)
        self.origin = os.path.join(self.root, "origin.git")
        self.dev = os.path.join(self.root, "dev")
        self.repo = os.path.join(self.root, "repo")
        self.data = os.path.join(self.root, "data")
        self.work_root = os.path.join(self.root, "wt-root")
        self.marker = os.path.join(self.root, "test-ran.marker")
        os.makedirs(self.work_root)
        git(self.root, "init", "-q", "--bare", "-b", "main", self.origin)
        git(self.root, "clone", "-q", self.origin, self.dev)
        self.commit(
            {"check.py": CHECK_PY, "build.py": BUILD_PY, "TASKS.md": TASKS}, "init"
        )
        git(self.root, "clone", "-q", self.origin, self.repo)

    def commit(self, files: dict, message: str = "c") -> str:
        """Ghi/xóa file (None = xóa) trong dev, commit và push. Trả về sha."""
        for name, content in files.items():
            path = os.path.join(self.dev, name)
            if content is None:
                if os.path.lexists(path):
                    os.remove(path)
            else:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
        git(self.dev, "add", "-A")
        git(self.dev, "commit", "-q", "--allow-empty", "-m", message)
        git(self.dev, "push", "-q", "origin", "HEAD:main")
        return git(self.dev, "rev-parse", "HEAD")

    def worktrees(self) -> list[str]:
        out = git(self.repo, "worktree", "list", "--porcelain")
        return [l for l in out.splitlines() if l.startswith("worktree ")]

    def config(self, **kw) -> Config:
        base = dict(
            token="test-token-123",
            repo_path=self.repo,
            build_cmd=command(sys.executable, "-X", "utf8", "build.py"),
            test_cmd=command(sys.executable, "-X", "utf8", "check.py", self.marker),
            test_timeout_sec=20,
            max_rounds=10,
            max_same_error=3,
            data_dir=self.data,
        )
        base.update(kw)
        return Config(**base)

    def history(self) -> list[dict]:
        import json
        path = os.path.join(self.data, "history.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
