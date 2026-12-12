import hashlib
import json
import subprocess
import sys
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import httpx

from modules.legacy import llm
from modules.legacy import storage
from modules.ops.interface import storage_admin
from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.ops.infrastructure.legacy_migration import _validate_decision, import_legacy
from modules.legacy.storage import DB_NAME, Storage, StorageError, connect
from modules.ops.interface.storage_admin import export_history, restore
from tests.conftest import TOKEN, start_server
from tests.support.mcp import mcp_session
from modules.verification.application.verifier import _Run, Verifier


@pytest.mark.asyncio
async def test_git_diagnostic_does_not_cross_live_boundary(tmp_path, monkeypatch, caplog):
    marker = "synthetic-remote-password-r13"
    raw = f"https://user:{marker}@git.invalid/project"
    cfg = Config(token="synthetic-mcp", repo_path=str(tmp_path), data_dir=str(tmp_path), test_cmd="test")
    verifier = Verifier(cfg.repo_path, "", "test", 10)

    def run(args, *unused):
        return _Run(128, raw, False) if args[3] in {"fetch", "rev-parse"} else _Run(0, "", False)

    monkeypatch.setattr(verifier, "_run", run)
    response = json.loads(await Engine(cfg, verifier).report_and_wait("report", "a" * 40))
    assert response["verdict"] == "continue"
    assert marker not in json.dumps(response) + caplog.text
    assert "git_resolve_failed" in response["next_instruction"]
    assert "128" in response["next_instruction"]


@pytest.mark.parametrize(("failure", "code", "phase"), [
    ("fetch", "git_resolve_failed", "git"), ("resolve", "git_resolve_failed", "git"),
    ("create", "git_worktree_add_failed", "git"), ("cleanup", "git_resolve_failed", "git"),
    ("build", "build_failed", "build"), ("test", "test_failed", "test"),
    ("timeout", "test_timeout", "test"), ("internal", "verifier_internal_error", "internal"),
])
async def test_diagnostic_destinations(tmp_path, monkeypatch, caplog, failure, code, phase):
    raw = "https://user:fixture-git-pass@git.invalid\nAuthorization: Bearer fixture-auth-value\nENV_NAME=fixture-env-value"
    secrets = ("fixture-git-pass", "fixture-auth-value", "fixture-env-value", "fixture-chained-cause")
    posted = []
    notifications = []

    def run(self, args, cwd, *unused):
        if cwd:
            if args[0] == "build":
                return _Run(4, raw, False) if failure == "build" else _Run(0, raw, False)
            return _Run(None if failure == "timeout" else 5, raw, failure == "timeout")
        command = args[3:5]
        if command[0] == "fetch":
            if failure == "internal":
                try:
                    raise OSError("fixture-chained-cause")
                except OSError as cause:
                    raise RuntimeError(raw) from cause
            return _Run(128 if failure == "fetch" else 0, raw, False)
        if command[0] == "rev-parse":
            return _Run(128, raw, False) if failure in {"fetch", "resolve", "cleanup"} else _Run(0, "a" * 40, False)
        if command == ["worktree", "add"]:
            return _Run(128, raw, False) if failure == "create" else _Run(0, raw, False)
        if failure == "cleanup":
            raise OSError(raw)
        return _Run(0, raw, False)

    def gateway(cfg, messages):
        posted.append(messages)
        instruction = f"Kiểm tra {phase}." if failure == "test" else ""
        return llm.Reply(json.dumps({"verdict": "continue" if instruction else "done",
                                     "next_instruction": instruction, "assessment": "Đánh giá"}), None, {})

    cfg = Config(token=TOKEN, host="127.0.0.1", port=0, repo_path=str(tmp_path),
                 data_dir=str(tmp_path), build_cmd="build", test_cmd="test", max_same_error=2,
                 llm_url="https://gateway.invalid", llm_key="synthetic-key", notify_url="https://hook.invalid")
    monkeypatch.setattr(Verifier, "_run", run)
    monkeypatch.setattr(llm, "complete", gateway)
    monkeypatch.setattr(Engine, "_notify", lambda self, payload, *_: notifications.append(payload))
    with start_server(cfg) as (base, _):
        assert httpx.post(base + "/mcp", json={}).status_code == 401
        async with mcp_session(base) as session:
            input_fields = {"summary": "synthetic report", "commit": "a" * 40}
            first = await session.call_tool("report_and_wait", input_fields)
            second = await session.call_tool("report_and_wait", input_fields)
    first, second = (json.loads(item.content[0].text) for item in (first, second))
    assert first["verdict"] == "continue" and second["verdict"] == "blocked"
    assert f"code={code}" in second["next_instruction"] and f"phase={phase}" in second["next_instruction"]
    if failure == "test":
        assert first["next_instruction"] == "Kiểm tra test."
    else:
        assert f"code={code}" in first["next_instruction"]
    assert len(posted) == len(notifications) == 1
    assert f"code={code}" in json.dumps(posted)
    output = tmp_path / "export.jsonl"
    export_history(tmp_path, output)
    wire = json.dumps([first, second, posted, notifications]) + caplog.text
    for secret in secrets:
        assert secret not in wire + output.read_text(encoding="utf-8")
        assert secret.encode() not in Storage(tmp_path).path.read_bytes()


def test_snapshot_after_publish_without_final_sync_is_unconfirmed(tmp_path):
    data, backups = tmp_path / "data", tmp_path / "backups"
    Storage(data)
    script = """
import os
import sys
from pathlib import Path
from modules.ops.interface import storage_admin

sync = storage_admin.sync_directory
def stop(path):
    if path.name.startswith("supervisor-"):
        os._exit(57)
    sync(path)
storage_admin.sync_directory = stop
storage_admin.backup(Path(sys.argv[1]), Path(sys.argv[2]))
"""
    result = subprocess.run([sys.executable, "-B", "-c", script, str(data), str(backups)],
                            cwd=Path(__file__).resolve().parents[1] / "src" / "backend", capture_output=True)
    assert result.returncode == 57 and not result.stdout
    candidate, = backups.glob("supervisor-*")
    with pytest.raises(StorageError, match="unconfirmed"):
        restore(candidate, tmp_path / "restore")


def test_legacy_impossible_all_done_cannot_create_authority(tmp_path):
    state = {"session": 1, "round": 1, "open": True, "last_signature": None, "same_count": 0}
    row = {"session": 1, "round": 1, "ts": "2000-01-01T00:00:00Z", "verifier": {"status": "pass"},
           "verdict": "continue", "rule": "all_done", "source": "hard_rule"}
    sources = {tmp_path / "state.json": json.dumps(state), tmp_path / "history.jsonl": json.dumps(row)}
    for path, contents in sources.items():
        path.write_text(contents, encoding="utf-8")
    with pytest.raises(StorageError, match="legacy_semantic_mismatch"):
        import_legacy(tmp_path, dry_run=False, legacy_cutoff="2000-01-01T01:00:00Z")
    assert not (tmp_path / "supervisor.sqlite3").exists()
    assert all(path.read_text(encoding="utf-8") == original for path, original in sources.items())


def _hot_journal(path):
    script = """
import os
import sys
from pathlib import Path
from modules.legacy.storage import connect

db = connect(Path(sys.argv[1]))
db.execute("PRAGMA cache_size=1")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE repositories SET config_key=?", ("uncommitted" * 50000,))
os._exit(54)
"""
    args = [sys.executable, "-B", "-c", script, str(path)]
    assert subprocess.run(args, cwd=Path(storage.__file__).parent, check=False).returncode == 54
    journal = path.with_name(DB_NAME + "-journal")
    assert journal.is_file()
    return journal


def _fingerprints(*paths):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


def test_v1_hot_journal_reject_preserves_both_artifacts(tmp_path):
    path = tmp_path / DB_NAME
    sql = (Path(storage.__file__).with_name("migrations") / "001_r1.sql").read_text(encoding="utf-8")
    with closing(connect(path, "rwc")) as db:
        db.executescript(sql)
        db.execute("INSERT INTO schema_migrations VALUES (1, ?, ?)", (
            hashlib.sha256(sql.encode()).hexdigest(), "2000-01-01T00:00:00Z",
        ))
        db.execute("PRAGMA user_version=1")
    journal = _hot_journal(path)
    before = _fingerprints(path, journal)
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        Storage(tmp_path)
    assert journal.is_file()
    assert _fingerprints(path, journal) == before


def test_invalid_earlier_session_cannot_hide_in_current_watermark(tmp_path):
    state = {"session": 2, "round": 1, "open": False, "last_signature": None, "same_count": 0}
    row = {"session": 1, "round": 1, "ts": "2000-01-01T00:00:00Z", "verifier": {"status": "pass"},
           "verdict": "blocked", "rule": "all_done", "source": "hard_rule"}
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "history.jsonl").write_text(
        "\n".join(map(json.dumps, [row, {**row, "session": 2, "verdict": "done"}])), encoding="utf-8")
    with pytest.raises(StorageError, match="legacy_semantic_mismatch.*line 1"):
        import_legacy(tmp_path, dry_run=False, legacy_cutoff="2000-01-01T01:00:00Z")
    assert not (tmp_path / DB_NAME).exists()


def test_exhaustive_legacy_base_decision_matrix():
    from itertools import product

    terminals = {("skipped", rule, "blocked", "hard_rule")
                 for rule in ("stop", "self_reported", "max_rounds")}
    terminals |= {("pass", "all_done", "done", "hard_rule"),
                  ("fail", "repeat_error", "blocked", "hard_rule"),
                  ("error", "repeat_error", "blocked", "hard_rule")}
    eligible = {("pass", "next_task"), ("fail", "fix_failure"), ("error", "fix_failure")}
    expected = terminals | {(s, r, "continue", "hard_rule") for s, r in eligible}
    expected |= {(s, r, v, "llm") for s, r in eligible for v in ("continue", "blocked")}
    expected |= {(s, r, "continue", "hard_rule_fallback") for s, r in eligible}
    for key in product(("skipped", "pass", "fail", "error"),
                       ("stop", "self_reported", "max_rounds", "all_done", "next_task", "repeat_error", "fix_failure"),
                       ("continue", "blocked", "done"), ("hard_rule", "llm", "hard_rule_fallback")):
        status, rule, verdict, source = key
        row = {"verifier": {"status": status}, "rule": rule, "verdict": verdict, "source": source}
        if source == "hard_rule_fallback":
            row["fallback_reason"] = "timeout"
        if key in expected:
            _validate_decision(row, 1)
        else:
            with pytest.raises(StorageError, match="legacy_semantic_mismatch"):
                _validate_decision(row, 1)


@pytest.mark.parametrize(("source", "verdict", "fields", "valid"), [
    ("llm", "continue", {"fallback_reason": "irrelevant_or_empty_instruction"}, True),
    ("llm", "blocked", {"fallback_reason": "irrelevant_or_empty_instruction"}, False),
    ("hard_rule_fallback", "continue", {}, False),
    ("hard_rule_fallback", "continue", {"fallback_reason": "rejected_verdict",
                                     "llm_verdict": "done", "overruled_by": "next_task"}, True),
    ("hard_rule_fallback", "continue", {"fallback_reason": "unsafe_instruction",
                                     "llm_verdict": "blocked", "overruled_by": "next_task"}, True),
    ("hard_rule_fallback", "continue", {"fallback_reason": "unsafe_instruction",
                                     "llm_verdict": "done", "overruled_by": "next_task"}, False),
    ("hard_rule_fallback", "continue", {"fallback_reason": "rejected_verdict",
                                     "llm_verdict": "done", "overruled_by": "fix_failure"}, False),
])
def test_legacy_override_metadata_matrix(source, verdict, fields, valid):
    row = {"verifier": {"status": "pass"}, "rule": "next_task",
           "source": source, "verdict": verdict, **fields}
    if valid:
        _validate_decision(row, 2)
    else:
        with pytest.raises(StorageError, match="legacy_semantic_mismatch"):
            _validate_decision(row, 2)


def test_unknown_hot_authority_and_incomplete_pair_unchanged(tmp_path):
    path = Storage(tmp_path).path
    with closing(connect(path)) as db:
        db.execute("PRAGMA user_version=77")
    journal = _hot_journal(path)
    before = _fingerprints(path, journal)
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        Storage(tmp_path)
    assert _fingerprints(path, journal) == before
    path.unlink()
    with pytest.raises(StorageError, match="incomplete"):
        Storage(tmp_path)
    assert not path.exists() and _fingerprints(journal)[journal.name] == before[journal.name]
    assert set(tmp_path.iterdir()) == {journal}


def test_authority_change_during_handle_open_rejects_without_recovery(tmp_path, monkeypatch):
    authority = Storage(tmp_path).path
    journal = _hot_journal(authority)
    replacement = tmp_path / "replacement"
    replacement.write_bytes(authority.read_bytes())
    real_open = storage._open_sqlite
    changed = False

    def interpose(path, mode):
        nonlocal changed
        if path == authority and mode == "rw":
            replacement.replace(authority)
            changed = True
        return real_open(path, mode)

    before = _fingerprints(authority, journal)
    monkeypatch.setattr(storage, "_open_sqlite", interpose)
    with pytest.raises(StorageError, match="changed during recovery"):
        Storage(tmp_path)
    assert changed and _fingerprints(authority, journal) == before
    assert set(tmp_path.iterdir()) == {authority, journal}


def test_read_only_inspection_failure_does_not_open_writable(tmp_path, monkeypatch):
    authority = Storage(tmp_path).path
    before = _fingerprints(authority)

    def denied(path, mode):
        assert mode == "ro"
        raise sqlite3.OperationalError("synthetic read-only failure")

    monkeypatch.setattr(storage, "_open_sqlite", denied)
    with pytest.raises(StorageError, match="cannot open"):
        Storage(tmp_path)
    assert _fingerprints(authority) == before and set(tmp_path.iterdir()) == {authority}


def test_v2_hot_recovery_keeps_committed_budget(tmp_path, monkeypatch):
    store = Storage(tmp_path)
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-04")
    assert store.reserve_strong_call(1)
    journal = _hot_journal(store.path)
    restarted = Storage(tmp_path)
    assert not journal.exists()
    assert not restarted.reserve_strong_call(1)
    with closing(connect(store.path, "ro")) as db:
        assert db.execute("SELECT config_key FROM repositories").fetchone()[0] == "configured-repository"


@pytest.mark.parametrize("failure", ["missing", "malformed", "manifest", "different_snapshot"])
def test_positive_confirmation_requires_exact_bound_receipt(tmp_path, failure):
    data, backups = tmp_path / "data", tmp_path / "backups"
    Storage(data)
    first = storage_admin.backup(data, backups)
    second = storage_admin.backup(data, backups)
    receipt = first / storage_admin.CONFIRMATION
    if failure == "missing":
        receipt.unlink()
    elif failure == "malformed":
        receipt.write_bytes(b"invalid confirmation database")
    elif failure == "manifest":
        manifest = first / storage_admin.MANIFEST
        manifest.write_bytes(manifest.read_bytes() + b" ")
    else:
        receipt.write_bytes((second / storage_admin.CONFIRMATION).read_bytes())
    with pytest.raises(StorageError, match="unconfirmed"):
        restore(first, tmp_path / "restored")


def test_combined_sync_and_marker_recreation_failure_preserves_last_good(tmp_path, monkeypatch):
    data, backups = tmp_path / "data", tmp_path / "backups"
    Storage(data)
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(storage_admin, "_backup_clock", lambda: now - timedelta(days=90))
    good = storage_admin.backup(data, backups)
    monkeypatch.setattr(storage_admin, "_backup_clock", lambda: now)
    before = _fingerprints(*good.iterdir())

    def fail_snapshot_sync(path):
        if path.name.startswith("supervisor-"):
            raise OSError("final snapshot sync failed")

    def cannot_touch(*args, **kwargs):
        raise OSError("marker recreation also failed")

    monkeypatch.setattr(storage_admin, "sync_directory", fail_snapshot_sync)
    monkeypatch.setattr(Path, "touch", cannot_touch)
    with pytest.raises(StorageError, match="backup_publication_uncertain"):
        storage_admin.backup(data, backups)
    candidate, = set(backups.glob("supervisor-*")) - {good}
    with pytest.raises(StorageError, match="unconfirmed"):
        restore(candidate, tmp_path / "unconfirmed")
    assert storage_admin.prune(backups, now=now) == 0
    assert _fingerprints(*good.iterdir()) == before
    restore(good, tmp_path / "good")


@pytest.mark.parametrize("point", ["write", "sync", "commit"])
def test_confirmation_failure_keeps_candidate_unconfirmed(tmp_path, monkeypatch, point):
    data, backups = tmp_path / "data", tmp_path / "backups"
    Storage(data)
    original = storage_admin.connect

    class FailedReceipt:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, sql, *args):
            if (point == "write" and sql.startswith("INSERT")) or (
                point == "sync" and sql.startswith("PRAGMA synchronous")
            ):
                raise sqlite3.OperationalError("synthetic confirmation failure")
            return self.db.execute(sql, *args)

        def commit(self):
            if point == "commit":
                raise sqlite3.OperationalError("synthetic confirmation publication failure")
            self.db.commit()

    def interpose(path, mode="rw"):
        db = original(path, mode)
        return FailedReceipt(db) if path.name == storage_admin.CONFIRMATION and mode == "rw" else db

    monkeypatch.setattr(storage_admin, "connect", interpose)
    with pytest.raises(StorageError, match="backup_confirmation_uncertain"):
        storage_admin.backup(data, backups)
    candidate, = backups.glob("supervisor-*")
    with pytest.raises(StorageError, match="unconfirmed"):
        restore(candidate, tmp_path / "restore")


@pytest.mark.parametrize("committed", [False, True])
def test_receipt_commit_not_cli_success_is_eligibility_boundary(tmp_path, committed):
    data, backups = tmp_path / "data", tmp_path / "backups"
    Storage(data)
    script = """
import os
import sys
from pathlib import Path
from contextlib import closing
from modules.legacy.storage import connect
from modules.ops.interface import storage_admin as admin

def stop(snapshot, values):
    if sys.argv[3] == "True":
        original(snapshot, values)
    else:
        db = connect(snapshot / admin.CONFIRMATION)
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO receipt VALUES (?, ?, ?, ?, ?)", values)
    os._exit(58)
original = admin._commit_confirmation
admin._commit_confirmation = stop
admin.backup(Path(sys.argv[1]), Path(sys.argv[2]))
"""
    result = subprocess.run([sys.executable, "-B", "-c", script, str(data), str(backups), str(committed)],
                            cwd=Path(storage.__file__).parent, capture_output=True)
    assert result.returncode == 58 and not result.stdout
    candidate, = backups.glob("supervisor-*")
    if committed:
        restore(candidate, tmp_path / "restored")
    else:
        with pytest.raises(StorageError, match="unconfirmed"):
            restore(candidate, tmp_path / "restored")


def test_concurrent_backup_restore_prune_keeps_confirmed_replacement(tmp_path):
    data, backups = tmp_path / "data", tmp_path / "backups"
    Storage(data)
    good = storage_admin.backup(data, backups)
    with ThreadPoolExecutor(max_workers=3) as pool:
        newer = pool.submit(storage_admin.backup, data, backups)
        pruning = pool.submit(storage_admin.prune, backups)
        restoring = pool.submit(restore, good, tmp_path / "restored")
        assert newer.result().is_dir()
        assert pruning.result() == 0
        restoring.result()
