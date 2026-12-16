"""Read object identities in a daemon-owned local repository without a checkout."""
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GitSnapshot:
    base_sha: str
    head_sha: str
    tree_sha: str


class LocalRepository:
    def __init__(self, git_dir: Path, git_executable: Path):
        self.git_dir = Path(git_dir).resolve(strict=True)
        self.git = Path(git_executable).resolve(strict=True)

    def _read(self, *args):
        env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS="1",
                   GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_GRAFT_FILE=os.devnull)
        proc = subprocess.run([self.git, "--git-dir", self.git_dir, "-c", "protocol.allow=never",
                               "-c", "core.fsmonitor=false", *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, env=env)
        if proc.returncode:
            raise ValueError("Git object or lineage check failed")
        return proc.stdout.decode("ascii").strip()

    def snapshot(self, base_sha, head_sha):
        for sha in (base_sha, head_sha):
            if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{40}", sha):
                raise ValueError("expected full commit SHA")
            if self._read("cat-file", "-t", sha) != "commit":
                raise ValueError("expected a commit")
        self._read("merge-base", "--is-ancestor", base_sha, head_sha)
        tree_sha = self._read("rev-parse", "--verify", head_sha + "^{tree}")
        if not re.fullmatch("[a-f0-9]{40}", tree_sha) or self._read("cat-file", "-t", tree_sha) != "tree":
            raise ValueError("invalid tree")
        return GitSnapshot(base_sha, head_sha, tree_sha)
