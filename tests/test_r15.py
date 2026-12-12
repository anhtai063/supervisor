import hashlib
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from modules.legacy import storage
from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.legacy.storage import DB_NAME, Storage, StorageError, connect
from modules.verification.application.verifier import _Run, Verifier


def _nonhot_crash(path):
    script = """
import os
import sys
from pathlib import Path
from modules.legacy.storage import connect

db = connect(Path(sys.argv[1]))
db.execute("PRAGMA cache_spill=OFF")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE llm_budget_days SET calls=99")
os._exit(56)
"""
    args = [sys.executable, "-B", "-c", script, str(path)]
    assert subprocess.run(args, cwd=Path(storage.__file__).parent, check=False).returncode == 56
    journal = path.with_name(DB_NAME + "-journal")
    assert journal.is_file()
    # SQLite itself accepts the committed image without requiring read-only rollback.
    with closing(connect(path, "ro")) as db:
        assert db.execute("SELECT calls FROM llm_budget_days").fetchone()[0] == 1
    return journal


def _seed_authority(root, monkeypatch):
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-05")
    store = Storage(root)
    assert store.reserve_strong_call(1)
    store.finalize(store.next_round(), None, 0, {
        "ts": "2026-12-05T00:00:00+00:00", "session": 1, "round": 1,
        "verdict": "done", "rule": "all_done", "source": "hard_rule",
        "verifier": {"status": "pass"},
    })
    return store.path


def _hashes(*paths):
    return [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]


def test_nonhot_crash_journal_allows_two_restarts(tmp_path, monkeypatch):
    path = _seed_authority(tmp_path, monkeypatch)
    journal = _nonhot_crash(path)
    before = _hashes(path, journal)
    for _ in range(2):
        restarted = Storage(tmp_path)
        assert [r["verdict"] for r in restarted.recent()] == ["done"]
        assert restarted.next_round().session == 2
        assert not restarted.reserve_strong_call(1)
        assert _hashes(path, journal) == before


@pytest.mark.parametrize("has_journal", [False, True])
def test_startup_rejects_active_sqlite_writer(tmp_path, monkeypatch, has_journal):
    path = _seed_authority(tmp_path, monkeypatch)
    with closing(connect(path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        if has_journal:
            writer.execute("UPDATE llm_budget_days SET calls=99")
        journal = path.with_name(DB_NAME + "-journal")
        assert journal.exists() == has_journal
        artifacts = (path, journal) if has_journal else (path,)
        before = _hashes(*artifacts)
        with pytest.raises(StorageError, match="writer is active"):
            Storage(tmp_path)
        assert _hashes(*artifacts) == before


@pytest.mark.parametrize("version", [1, 91])
def test_incompatible_nonhot_authority_stays_unchanged(tmp_path, monkeypatch, version):
    path = _seed_authority(tmp_path, monkeypatch)
    with closing(connect(path)) as db:
        db.execute(f"PRAGMA user_version={version}")
    journal = _nonhot_crash(path)
    before = _hashes(path, journal)
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        Storage(tmp_path)
    assert _hashes(path, journal) == before
    assert set(tmp_path.iterdir()) == {path, journal}


def test_nonhot_preflight_rejects_same_bytes_replacement(tmp_path, monkeypatch):
    path = _seed_authority(tmp_path, monkeypatch)
    journal = _nonhot_crash(path)
    replacement = tmp_path / "replacement"
    before = _hashes(path, journal)
    real_open = storage._open_sqlite

    def interpose(candidate, mode):
        if candidate == path and mode == "rw":
            # Alter the journal identity while the validated DB read lock is held.
            replacement.write_bytes(journal.read_bytes())
            replacement.replace(journal)
        return real_open(candidate, mode)

    monkeypatch.setattr(storage, "_open_sqlite", interpose)
    with pytest.raises(StorageError, match="changed during preflight"):
        Storage(tmp_path)
    assert _hashes(path, journal) == before
    assert set(tmp_path.iterdir()) == {path, journal}


A, B, PASS = ("a" * 40, "b" * 40, "c" * 40)
SENTINEL = "synthetic-git-credential-r15"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    cfg = Config(token="synthetic-mcp", data_dir=str(tmp_path), repo_path=str(tmp_path),
                 test_cmd="test", max_same_error=2)
    verifier = Verifier(cfg.repo_path, "", "test", 10)

    def run(args, cwd, *unused):
        if cwd:
            return _Run(0, "", False)
        operation = args[3:5]
        if operation[0] == "rev-parse":
            if args[-1] == PASS + "^{commit}":
                return _Run(0, PASS, False)
            return _Run(128, f"https://user:{SENTINEL}@git.invalid/repo", False)
        if operation == ["worktree", "add"]:
            worktree = Path(args[6])
            worktree.mkdir()
            (worktree / "TASKS.md").write_text("- [ ] next task\n", encoding="utf-8")
        return _Run(0, "", False)

    monkeypatch.setattr(verifier, "_run", run)
    return Engine(cfg, verifier)


@pytest.mark.parametrize(("commits", "verdicts", "counts"), [
    ((A, B), ("continue", "continue"), (1, 1)),
    ((A, A), ("continue", "blocked"), (1, 0)),
    ((A, PASS, A), ("continue", "continue", "continue"), (1, 0, 1)),
])
async def test_resolve_repeat_threshold_and_resets(engine, commits, verdicts, counts):
    signatures = []
    for commit, verdict, count in zip(commits, verdicts, counts, strict=True):
        live = await engine.report_and_wait("report", commit)
        assert SENTINEL not in live
        assert json.loads(live)["verdict"] == verdict
        row = engine.storage.recent()[-1]
        signatures.append(row["verifier"]["signature"])
        assert row["verifier"]["resolved_commit"] == (PASS if commit == PASS else None)
        assert engine.storage.next_round().prev_same_count == count
        if commit != PASS:
            assert "git_resolve_failed" in live
    if commits == (A, B):
        assert signatures[0] != signatures[1]
    else:
        assert signatures[0] == signatures[-1]
    assert SENTINEL.encode() not in engine.storage.path.read_bytes()


def test_invalid_sha_never_participates_in_trusted_signature(engine, monkeypatch):
    def must_not_run(*args):
        pytest.fail("invalid SHA reached the subprocess boundary")

    monkeypatch.setattr(engine.verifier, "_run", must_not_run)
    first = engine.verifier.verify(f"{A}-{SENTINEL}")
    second = engine.verifier.verify(f"{B}-{SENTINEL}")
    assert first.diagnostic_code == second.diagnostic_code == "commit_invalid"
    assert first.signature == second.signature
    assert first.resolved_commit is second.resolved_commit is None
