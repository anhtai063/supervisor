import hashlib
import json
import shlex
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

import pytest

from modules.legacy import llm
from modules.ops.infrastructure import legacy_migration
from modules.legacy import storage
from modules.ops.interface import storage_admin
from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.ops.infrastructure.legacy_migration import import_legacy
from modules.legacy.storage import DB_NAME, Storage, StorageError, connect
from modules.ops.interface.storage_admin import backup, export_history, prune, restore, validate_database
from modules.verification.application.verifier import Verifier, VerifyResult, _Run


def record(ctx, verdict="continue", **extra):
    return {"ts": "2026-12-04T00:00:00+00:00", "session": ctx.session, "round": ctx.round_no,
            "rule": "next_task", "source": "hard_rule", "verdict": verdict,
            "verifier": {"status": "pass"}, **extra}


def commit_round(store, verdict="continue"):
    ctx = store.next_round()
    store.finalize(ctx, None, 0, record(ctx, verdict))


def test_atomic_finalize_and_restart(tmp_path):
    store = Storage(tmp_path)
    commit_round(store)
    commit_round(store, "done")
    restarted = Storage(tmp_path)
    assert [(r["round"], r["verdict"]) for r in restarted.recent()] == [(1, "continue"), (2, "done")]
    assert (restarted.next_round().session, restarted.next_round().round_no) == (2, 1)
    with closing(connect(store.path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 2
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 1000


def test_restart_after_process_exit_preserves_committed_verdict(tmp_path):
    store = Storage(tmp_path)
    commit_round(store, "done")
    source = Path(__file__).resolve().parents[1] / "src" / "backend"
    script = """
import os
import sys
from pathlib import Path
from modules.legacy.storage import connect

db = connect(Path(sys.argv[1]))
db.execute("PRAGMA cache_size=1")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE rounds SET history_json=?", ("uncommitted" * 20000,))
os._exit(53)
"""
    result = subprocess.run([sys.executable, "-c", script, str(store.path)], cwd=source, check=False)
    assert result.returncode == 53
    assert store.path.with_name(DB_NAME + "-journal").exists()
    restarted = Storage(tmp_path)
    assert [row["verdict"] for row in restarted.recent()] == ["done"]
    assert restarted.next_round().session == 2


@pytest.mark.parametrize("checkpoint", ["before_commit", "before_publish", "after_publish"])
def test_initialization_survives_process_exit(tmp_path, checkpoint):
    script = """
import os
import sys
from pathlib import Path
from modules.legacy import storage

root, checkpoint = Path(sys.argv[1]), sys.argv[2]
initialize, publish = storage.initialize, storage.publish_new
def initialize_then_exit(db):
    initialize(db)
    os._exit(51)
def publish_or_exit(staged, authority):
    if checkpoint == "after_publish":
        publish(staged, authority)
    os._exit(51)
if checkpoint == "before_commit":
    storage.initialize = initialize_then_exit
else:
    storage.publish_new = publish_or_exit
storage.Storage(root)
"""
    source = Path(__file__).resolve().parents[1] / "src" / "backend"
    args = [sys.executable, "-B", "-c", script, str(tmp_path), checkpoint]
    assert subprocess.run(args, cwd=source, check=False).returncode == 51
    authority = tmp_path / DB_NAME
    assert authority.exists() == (checkpoint == "after_publish")
    assert list(tmp_path.glob(".supervisor-init-*"))
    restarted = Storage(tmp_path)
    validate_database(restarted.path)
    assert restarted.next_round().revision == 0


def test_competing_initializers_keep_winning_authority(tmp_path, monkeypatch):
    barrier = Barrier(2)
    original = storage.publish_new

    def competing(staged, authority):
        barrier.wait(timeout=5)
        original(staged, authority)

    monkeypatch.setattr(storage, "publish_new", competing)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(Storage, [tmp_path, tmp_path]))
    commit_round(first)
    assert first.reserve_strong_call(1)
    assert second.recent() == first.recent()
    restarted = Storage(tmp_path)
    assert restarted.recent() == first.recent() and not restarted.reserve_strong_call(1)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX publication uses a staging hardlink")
def test_startup_revalidates_after_staging_hardlink_is_removed(tmp_path, monkeypatch):
    first = Storage(tmp_path)
    staged = tmp_path / "staged"
    staged.hardlink_to(first.path)
    check_idle = storage._check_idle_authority

    def unlink_during_preflight(path, artifacts):
        staged.unlink(missing_ok=True)
        check_idle(path, artifacts)

    monkeypatch.setattr(storage, "_check_idle_authority", unlink_during_preflight)
    restarted = Storage(tmp_path)
    assert restarted.next_round() == first.next_round()


@pytest.mark.parametrize("contents", [b"", b"unrecognized database"])
def test_unknown_authority_is_preserved(tmp_path, contents):
    authority = tmp_path / DB_NAME
    authority.write_bytes(contents)
    with pytest.raises(StorageError, match="schema|open Supervisor storage"):
        Storage(tmp_path)
    assert authority.read_bytes() == contents


def test_initialization_refuses_unmigrated_legacy(tmp_path):
    legacy_files(tmp_path)
    with pytest.raises(StorageError, match="explicit migration"):
        Storage(tmp_path)
    assert not (tmp_path / DB_NAME).exists()
    assert not list(tmp_path.glob(".supervisor-init-*"))


def test_rollback_after_round_insert_on_disk_full(tmp_path, monkeypatch):
    store = Storage(tmp_path)

    def fail(db, *args):
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == 1
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(store, "_write_session", fail)
    with pytest.raises(StorageError, match="not confirmed"):
        commit_round(store)
    assert store.recent() == []
    assert Storage(tmp_path).next_round().revision == 0


@pytest.mark.parametrize("durable", [False, True])
def test_commit_failure_and_reconciliation(tmp_path, monkeypatch, durable):
    store = Storage(tmp_path)

    def uncertain(db):
        if durable:
            db.commit()
        raise sqlite3.OperationalError("synthetic ambiguous commit")

    monkeypatch.setattr(store, "_commit", uncertain)
    if durable:
        commit_round(store)
    else:
        with pytest.raises(StorageError, match="not confirmed"):
            commit_round(store)
    assert len(Storage(tmp_path).recent()) == int(durable)
    assert Storage(tmp_path).next_round().revision == int(durable)


def test_ambiguous_commit_with_unavailable_probe_fails_closed(tmp_path, monkeypatch):
    store = Storage(tmp_path)
    monkeypatch.setattr(store, "_commit", Mock(side_effect=sqlite3.OperationalError))
    monkeypatch.setattr(store, "_has_write", Mock(side_effect=StorageError("probe unavailable")))
    with pytest.raises(StorageError, match="probe unavailable"):
        commit_round(store)
    assert not store.recent()


def test_sqlite_busy_is_bounded(tmp_path):
    store = Storage(tmp_path)
    with closing(connect(store.path)) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        start = time.monotonic()
        with pytest.raises(StorageError, match="not confirmed"):
            commit_round(store)
        assert 0.5 < time.monotonic() - start < 5
    assert store.recent() == []


def test_concurrent_stale_revision_rejected(tmp_path):
    store = Storage(tmp_path)
    barrier = Barrier(2)

    def writer():
        ctx = store.next_round()
        barrier.wait(timeout=5)
        try:
            store.finalize(ctx, None, 0, record(ctx))
            return True
        except StorageError as exc:
            assert "stale" in str(exc)
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(writer) for _ in range(2)]
        assert sorted(future.result() for future in futures) == [False, True]
    assert len(store.recent()) == 1


def test_budget_concurrent_and_utc_boundary(tmp_path, monkeypatch):
    store = Storage(tmp_path)
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-04")
    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(lambda _: store.reserve_strong_call(2), range(5)))
    assert sum(outcomes) == 2
    restarted = Storage(tmp_path)
    assert not restarted.reserve_strong_call(2)
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-05")
    assert restarted.reserve_strong_call(2)
    with closing(connect(store.path, "ro")) as db:
        assert {tuple(row) for row in db.execute("SELECT * FROM llm_budget_days")} == {
            ("2026-12-04", 2), ("2026-12-05", 1),
        }


def legacy_files(root):
    # One real legacy row with untrusted textual fields that must be dropped.
    ctx = storage.RoundContext(1, 1, None, 0, 0)
    row = record(ctx, "done", rule="all_done", assessment="legacy-free-text-sentinel")
    state = {"session": 1, "round": 1, "last_signature": None, "same_count": 0,
             "open": False, "strong_day": "2026-12-04", "strong_calls": 7}
    (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (root / "history.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    return state, row


@pytest.fixture
def cutover_clock(monkeypatch):
    monkeypatch.setattr(legacy_migration, "_clock", lambda: datetime(2026, 12, 10, tzinfo=timezone.utc))


def write_legacy(root, state, *rows):
    (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (root / "history.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_cutover_does_not_regrant_quota_after_local_rollover(tmp_path, monkeypatch, cutover_clock):
    state, row = legacy_files(tmp_path)
    state["strong_calls"] = 1
    write_legacy(tmp_path, state, {**row, "ts": "2026-12-03T18:00:00+00:00"})
    import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T01:05:00+07:00")
    store = Storage(tmp_path)
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-03")
    assert sum(store.reserve_strong_call(7) for _ in range(7)) == 0


def test_matching_watermark_does_not_hide_repeat_counter_mismatch(tmp_path, cutover_clock):
    state, row = legacy_files(tmp_path)
    write_legacy(tmp_path, {**state, "open": True, "last_signature": "a" * 40, "same_count": 1},
                 {**row, "verdict": "continue", "rule": "next_task"})
    with pytest.raises(StorageError, match="legacy_repeat_counter_mismatch"):
        import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T12:00:00Z")
    assert not (tmp_path / DB_NAME).exists()


@pytest.mark.parametrize(("sequence", "expected"), [
    (("a", "a"), ("a", 2)),
    (("a", "a", "b"), ("b", 1)),
    (("a", "pass"), (None, 0)),
    (("a", "a", "stop"), ("a", 2)),
    (("a", "self_reported"), ("a", 1)),
    (("a", "max_rounds"), ("a", 1)),
    (("a", "repeat_error"), ("a", 2)),
    (("a", "llm_block"), ("a", 2)),
    (("a", "stop", "b"), ("b", 1)),
    (("stop",), (None, 0)),
])
def test_repeat_counter_matches_legacy_rules(tmp_path, cutover_clock, sequence, expected):
    terminal = {"stop", "self_reported", "max_rounds", "repeat_error", "llm_block"}
    session, number = 1, 1
    rows = []
    for item in sequence:
        ctx = storage.RoundContext(session, number, None, 0, 0)
        if item in {"stop", "self_reported", "max_rounds"}:
            row = record(ctx, "blocked", rule=item, verifier={"status": "skipped"})
        elif item == "pass":
            row = record(ctx)
        else:
            row = record(ctx, "blocked" if item in terminal else "continue",
                         rule="repeat_error" if item == "repeat_error" else "fix_failure",
                         source="llm" if item == "llm_block" else "hard_rule",
                         verifier={"status": "fail" if item == "a" else "error",
                                   "signature": (item if item in {"a", "b"} else "a") * 40})
        rows.append(row)
        if item in terminal:
            session, number = session + 1, 1
        else:
            number += 1
    sig, count = expected
    state = {"session": rows[-1]["session"], "round": rows[-1]["round"],
             "open": rows[-1]["verdict"] == "continue",
             "last_signature": sig * 40 if sig else None, "same_count": count}
    write_legacy(tmp_path, state, *rows)
    assert import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T12:00:00Z")["status"] == "imported"
    with closing(connect(tmp_path / DB_NAME, "ro")) as db:
        row = db.execute("SELECT last_signature, same_count FROM sessions ORDER BY session_no DESC").fetchone()
        assert tuple(row) == (state["last_signature"], state["same_count"])


@pytest.mark.parametrize(("sig", "count", "evidence", "error"), [
    ("a", 1, "valid", "legacy_repeat_counter_mismatch"),
    ("a", 3, "valid", "legacy_repeat_counter_mismatch"),
    ("b", 2, "valid", "legacy_repeat_counter_mismatch"),
    ("a", 2, "missing_signature", "legacy_repeat_evidence_invalid"),
    ("a", 2, "unknown_skip", "legacy_repeat_evidence_invalid"),
])
def test_repeat_counter_discrepancies_block_cutover(tmp_path, cutover_clock, sig, count, evidence, error):
    rows = [record(storage.RoundContext(1, number, None, 0, 0), rule="fix_failure",
                   verifier={"status": "fail", "signature": "a" * 40}) for number in range(1, 4)]
    rows[0] = record(storage.RoundContext(1, 1, None, 0, 0))
    if evidence == "missing_signature":
        rows[-1]["verifier"].pop("signature")
    elif evidence == "unknown_skip":
        rows[-1]["verifier"] = {"status": "skipped"}
    state = {"session": 1, "round": 3, "open": True, "last_signature": sig * 40, "same_count": count}
    write_legacy(tmp_path, state, *rows)
    with pytest.raises(StorageError, match=error):
        import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T12:00:00Z")
    assert not (tmp_path / DB_NAME).exists()


def test_legacy_migration_dry_run_apply_repeat_and_protected_budget(tmp_path, monkeypatch, cutover_clock):
    legacy_files(tmp_path)
    original = [(tmp_path / name).read_bytes() for name in storage.LEGACY_NAMES]
    cutoff = "2026-12-04T07:45:00+07:00"
    dry = import_legacy(tmp_path, dry_run=True, legacy_cutoff=cutoff)
    assert dry["status"] == "dry_run_ok" and dry["rounds"] == 1
    assert len(dry["digest"]) == 64 and not (tmp_path / DB_NAME).exists()
    assert dry["legacy_calls"] == 7 and dry["first_safe_utc_day"] == "2026-12-05"
    assert import_legacy(tmp_path, dry_run=False, legacy_cutoff=cutoff) == {**dry, "status": "imported"}
    assert import_legacy(tmp_path, dry_run=False, legacy_cutoff=cutoff) == {**dry, "status": "already_imported"}
    with pytest.raises(StorageError, match="cutover_boundary_mismatch"):
        import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T07:46:00+07:00")
    store = Storage(tmp_path)
    assert len(store.recent()) == 1 and store.next_round().session == 2
    assert b"legacy-free-text-sentinel" not in store.path.read_bytes()
    for day in ("2026-12-03", "2026-12-04"):
        monkeypatch.setattr(storage, "utc_day", lambda: day)
        assert not store.reserve_strong_call(7)
    with closing(connect(store.path)) as db:
        assert db.execute("SELECT count(*) FROM llm_budget_days").fetchone()[0] == 0
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-05")
    assert store.reserve_strong_call(7)
    assert original == [(tmp_path / name).read_bytes() for name in storage.LEGACY_NAMES]


@pytest.mark.parametrize(("cutoff", "first_safe"), [
    ("2026-12-04T23:59:59Z", "2026-12-05"),
    ("2026-12-05T00:00:00+00:00", "2026-12-05"),
    ("2026-12-05T00:00:00.000001Z", "2026-12-06"),
    ("2026-12-05T05:45:00+05:45", "2026-12-05"),
    ("2026-12-04T20:30:00-03:30", "2026-12-05"),
])
@pytest.mark.parametrize("calls", [0, 7, 11])
def test_guard_opens_only_at_verified_utc_boundary(tmp_path, monkeypatch, cutover_clock, cutoff, first_safe, calls):
    state, row = legacy_files(tmp_path)
    write_legacy(tmp_path, {**state, "strong_calls": calls}, row)
    result = import_legacy(tmp_path, dry_run=False, legacy_cutoff=cutoff)
    assert result["legacy_calls"] == calls and result["first_safe_utc_day"] == first_safe
    guarded_day = (datetime.fromisoformat(first_safe).date() - timedelta(days=1)).isoformat()
    store = Storage(tmp_path)
    monkeypatch.setattr(storage, "utc_day", lambda: guarded_day)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert not any(pool.map(store.reserve_strong_call, (1, 7, 100, 10_000)))
    assert not Storage(tmp_path).reserve_strong_call(99)
    monkeypatch.setattr(storage, "utc_day", lambda: first_safe)
    assert store.reserve_strong_call(1)
    assert not Storage(tmp_path).reserve_strong_call(1)
    monkeypatch.setattr(storage, "utc_day", lambda: guarded_day)
    assert not Storage(tmp_path).reserve_strong_call(100)


@pytest.mark.parametrize("missing", ["strong_day", "strong_calls", None])
def test_budget_field_pair_validation(tmp_path, cutover_clock, missing):
    state, row = legacy_files(tmp_path)
    cutoff = "2026-12-04T12:00:00Z"
    if missing:
        del state[missing]
        write_legacy(tmp_path, state, row)
        with pytest.raises(StorageError, match="invalid legacy state or budget"):
            import_legacy(tmp_path, dry_run=True, legacy_cutoff=cutoff)
        return
    del state["strong_day"], state["strong_calls"]
    write_legacy(tmp_path, state, row)
    result = import_legacy(tmp_path, dry_run=True, legacy_cutoff=cutoff)
    assert result["legacy_calls"] is None and result["first_safe_utc_day"] == "2026-12-05"
    write_legacy(tmp_path, {**state, "open": True}, row)
    with pytest.raises(StorageError, match="watermark"):
        import_legacy(tmp_path, dry_run=True, legacy_cutoff=cutoff)


@pytest.mark.parametrize(("field", "value"), [
    ("strong_day", None), ("strong_day", "2026-02-30"), ("strong_day", "20261204"),
    ("strong_calls", True), ("strong_calls", -1), ("strong_calls", "7"), ("strong_calls", 2**63),
])
def test_invalid_legacy_budget_is_rejected(tmp_path, cutover_clock, field, value):
    state, row = legacy_files(tmp_path)
    write_legacy(tmp_path, {**state, field: value}, row)
    with pytest.raises(StorageError, match="invalid legacy state or budget"):
        import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T12:00:00Z")
    assert not (tmp_path / DB_NAME).exists()


@pytest.mark.parametrize("cutoff", [
    None, "2026-12-04T12:00:00", "2026-12-04T12:00:00-00:00", "2026-12-04T12:00:00+07:99",
    "2026-12-04T00:00:00Z", "2026-12-03T23:00:00Z", "2026-12-11T00:00:00Z",
])
def test_unverified_cutoff_fails_closed(tmp_path, cutover_clock, cutoff):
    legacy_files(tmp_path)
    with pytest.raises(StorageError, match="cutover_boundary_unverified"):
        import_legacy(tmp_path, dry_run=True, legacy_cutoff=cutoff)
    assert not (tmp_path / DB_NAME).exists()


async def test_guard_uses_existing_fallback_without_calling_gateway(tmp_path, monkeypatch, cutover_clock):
    legacy_files(tmp_path)
    import_legacy(tmp_path, dry_run=False, legacy_cutoff="2026-12-04T12:00:00Z")
    monkeypatch.setattr(storage, "utc_day", lambda: "2026-12-04")
    gateway = Mock()
    monkeypatch.setattr(llm, "complete", gateway)
    verifier = Mock()
    verifier.verify.return_value = VerifyResult(status="pass", tasks_md="- [ ] A")
    engine = Engine(Config(token="test", data_dir=str(tmp_path), repo_path=str(tmp_path),
                           llm_url="https://gateway.invalid", llm_key="test-key"), verifier)
    result = json.loads(await engine.report_and_wait("report", "a" * 40))
    assert result["verdict"] == "continue"
    assert engine.storage.recent()[-1]["fallback_reason"] == "daily_strong_budget"
    gateway.assert_not_called()


@pytest.mark.parametrize(("variant", "message"), [
    ("malformed", "line 2"), ("duplicate", "duplicate"), ("gap", "ordering"),
    ("watermark", "watermark"), ("budget", "budget"), ("missing", "both legacy"),
])
def test_legacy_inconsistencies_block_cutover(tmp_path, variant, message):
    state, row = legacy_files(tmp_path)
    path = tmp_path / "history.jsonl"
    if variant == "malformed":
        path.write_text(json.dumps(row) + "\n{bad\n", encoding="utf-8")
    elif variant == "duplicate":
        path.write_text((json.dumps(row) + "\n") * 2, encoding="utf-8")
    elif variant == "gap":
        path.write_text(json.dumps({**row, "round": 2}), encoding="utf-8")
    elif variant == "watermark":
        (tmp_path / "state.json").write_text(json.dumps({**state, "round": 2}), encoding="utf-8")
    elif variant == "budget":
        (tmp_path / "state.json").write_text(json.dumps({**state, "strong_day": ""}), encoding="utf-8")
    else:
        path.unlink()
    with pytest.raises(StorageError, match=message):
        import_legacy(tmp_path, dry_run=False)
    assert not (tmp_path / DB_NAME).exists()


def test_jsonl_export_snapshot_and_show_history(tmp_path, monkeypatch):
    store = Storage(tmp_path)
    commit_round(store)
    target = tmp_path / "history.export.jsonl"
    original = Path.replace

    def publish(path, destination):
        commit_round(store)
        return original(path, destination)

    monkeypatch.setattr(Path, "replace", publish)
    assert export_history(tmp_path, target) == 1
    assert [json.loads(line)["round"] for line in target.read_text(encoding="utf-8").splitlines()] == [1]
    assert len(store.recent()) == 2
    script = Path(__file__).resolve().parents[1] / "tools" / "show_history.py"
    output = subprocess.check_output([sys.executable, "-X", "utf8", str(script), str(target)],
                                     encoding="utf-8")
    assert "Phiên 1 · Vòng 1" in output
    with pytest.raises(StorageError, match="destination"):
        export_history(tmp_path, tmp_path / DB_NAME)


def test_backup_restore_and_retention(tmp_path, monkeypatch):
    source = tmp_path / "data"
    store = Storage(source)
    commit_round(store)
    root = tmp_path / "backups"
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(storage_admin, "_backup_clock", lambda: now - timedelta(days=90))
    snapshot = backup(source, root)
    restored = tmp_path / "restored"
    restore(snapshot, restored)
    validate_database(restored / DB_NAME)
    assert Storage(restored).recent() == store.recent()
    with pytest.raises(FileExistsError):
        restore(snapshot, restored)
    old = snapshot
    monkeypatch.setattr(storage_admin, "_backup_clock", lambda: now)
    recent = backup(source, root)
    unknown = root / "unmanaged"
    unknown.mkdir()
    assert prune(root, now=datetime.now(timezone.utc) + timedelta(days=1)) == 1
    assert not old.exists() and unknown.is_dir() and recent.is_dir()


def test_backup_reports_uncertain_publication_when_parent_sync_fails(tmp_path, monkeypatch):
    data = tmp_path / "data"
    store = Storage(data)
    commit_round(store)
    root = tmp_path / "backups"
    previous = backup(data, root)

    def sync_directory(path):
        if path == root and len(list(root.glob("supervisor-*"))) > 1:
            raise OSError("synthetic parent sync failure")

    monkeypatch.setattr(storage_admin, "sync_directory", sync_directory)
    with pytest.raises(StorageError, match="backup_publication_uncertain"):
        backup(data, root)
    pending, = set(root.glob("supervisor-*")) - {previous}
    assert (previous / "manifest.json").is_file()
    with pytest.raises(StorageError, match="publication"):
        restore(pending, tmp_path / "unconfirmed-restore")


def test_backup_publication_order(tmp_path, monkeypatch):
    root = tmp_path / "backups"
    root.mkdir()
    data = tmp_path / "data"
    Storage(data)
    events = []
    rename = storage_admin.rename_snapshot

    def move(staged, destination):
        assert (staged / storage_admin.CONFIRMATION).is_file()
        with closing(connect(staged / storage_admin.CONFIRMATION, "ro")) as receipt:
            assert receipt.execute("SELECT count(*) FROM receipt").fetchone()[0] == 0
        manifest = json.loads((staged / storage_admin.MANIFEST).read_text(encoding="utf-8"))
        assert manifest["sha256"] == storage_admin._checksum(staged / DB_NAME)
        events.append("publish")
        rename(staged, destination)

    def sync_dir(path):
        name = path.name
        if name.startswith(".supervisor-backup-"):
            name = "staging parent"
        elif name.startswith("supervisor-"):
            name = "snapshot sync before confirmation"
        events.append(name)

    monkeypatch.setattr(storage_admin.os, "fsync", lambda fd: events.append("file fsync"))
    monkeypatch.setattr(storage_admin, "sync_directory", sync_dir)
    monkeypatch.setattr(storage_admin, "rename_snapshot", move)
    assert backup(data, root).is_dir()
    assert events == ["file fsync", "file fsync", "file fsync", "snapshot", "publish",
                      "staging parent", "backups", "snapshot sync before confirmation"]


@pytest.mark.parametrize("failure", ["file", "staging directory", "rename", "final snapshot sync"])
def test_backup_failure_preserves_previous_snapshot(tmp_path, monkeypatch, failure):
    data = tmp_path / "data"
    Storage(data)
    root = tmp_path / "backups"
    previous = backup(data, root)
    original = {file.name: file.read_bytes() for file in previous.iterdir()}

    def fail(*args):
        raise OSError("synthetic backup failure")

    if failure == "file":
        monkeypatch.setattr(storage_admin.os, "fsync", fail)
    elif failure == "rename":
        monkeypatch.setattr(storage_admin, "rename_snapshot", fail)
    else:
        def sync_directory(path):
            if (path.name == "snapshot" if failure == "staging directory" else path.name.startswith("supervisor-")):
                fail()
        monkeypatch.setattr(storage_admin, "sync_directory", sync_directory)
    expected = StorageError if failure == "final snapshot sync" else OSError
    with pytest.raises(expected, match="backup"):
        backup(data, root)
    assert {file.name: file.read_bytes() for file in previous.iterdir()} == original
    new = set(root.glob("supervisor-*")) - {previous}
    if failure == "final snapshot sync":
        pending, = new
        with closing(connect(pending / storage_admin.CONFIRMATION, "ro")) as receipt:
            assert receipt.execute("SELECT count(*) FROM receipt").fetchone()[0] == 0
        with pytest.raises(StorageError, match="unconfirmed"):
            restore(pending, tmp_path / "restored")
    else:
        assert not new


def test_backup_publish_refuses_existing_snapshot_even_if_empty(tmp_path):
    staged, destination = tmp_path / "staged", tmp_path / "destination"
    staged.mkdir()
    destination.mkdir()
    with pytest.raises(OSError):
        storage_admin._publish_backup(staged, destination)
    assert staged.is_dir() and not list(destination.iterdir())


@pytest.mark.parametrize("checkpoint", ["before_publish", "after_publish"])
def test_backup_crash_keeps_last_good_and_quarantines_incomplete(tmp_path, checkpoint):
    data = tmp_path / "data"
    Storage(data)
    root = tmp_path / "backups"
    previous = backup(data, root)
    script = """
import os
import sys
from pathlib import Path
from modules.ops.interface import storage_admin

root, data, checkpoint = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
rename = storage_admin.rename_snapshot
def stop(staged, destination):
    if checkpoint == "after_publish":
        rename(staged, destination)
    os._exit(59)
storage_admin.rename_snapshot = stop
storage_admin.backup(data, root)
"""
    source = Path(__file__).resolve().parents[1] / "src" / "backend"
    args = [sys.executable, "-B", "-c", script, str(root), str(data), checkpoint]
    assert subprocess.run(args, cwd=source, check=False).returncode == 59
    new = set(root.glob("supervisor-*")) - {previous}
    if checkpoint == "after_publish":
        pending, = new
        with pytest.raises(StorageError, match="unconfirmed"):
            restore(pending, tmp_path / "bad-restore")
    else:
        assert not new
    assert prune(root, now=datetime.now(timezone.utc) + timedelta(days=90)) == 0
    restore(previous, tmp_path / "good-restore")


def test_online_backup_stays_consistent_with_concurrent_writer(tmp_path, monkeypatch):
    data = tmp_path / "data"
    store = Storage(data)
    commit_round(store)
    with closing(connect(store.path)) as db:
        db.execute("UPDATE rounds SET history_json=?", (json.dumps({"padding": "a" * 800_000}),))
    wrote = False

    class CopyWithWriter:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return getattr(self.db, name)

        def backup(self, destination, *, pages, progress, sleep):
            def writer(status, remaining, total):
                nonlocal wrote
                if remaining and not wrote:
                    commit_round(store, "done")
                    wrote = True
                progress(status, remaining, total)
            self.db.backup(destination, pages=pages, progress=writer, sleep=sleep)

    def connect_with_writer(path, mode="rw"):
        db = connect(path, mode)
        return CopyWithWriter(db) if path == store.path else db

    monkeypatch.setattr(storage_admin, "connect", connect_with_writer)
    snapshot = backup(data, tmp_path / "backups")
    restored = tmp_path / "restored"
    restore(snapshot, restored)
    assert wrote and Storage(restored).recent() == store.recent()


def test_restore_rejects_checksum_failure(tmp_path):
    store = Storage(tmp_path / "source")
    snapshot = backup(store.path.parent, tmp_path / "backups")
    with (snapshot / DB_NAME).open("ab") as target:
        target.write(b"corrupt")
    with pytest.raises(StorageError, match="checksum"):
        restore(snapshot, tmp_path / "restored")
    assert not (tmp_path / "restored" / DB_NAME).exists()


@pytest.mark.parametrize("mismatch", ["version", "checksum"])
def test_schema_mismatch_refuses_startup(tmp_path, mismatch):
    store = Storage(tmp_path)
    with closing(connect(store.path)) as db:
        db.execute("PRAGMA user_version=99" if mismatch == "version" else
                   "UPDATE schema_migrations SET checksum='wrong'")
    with pytest.raises(StorageError, match="schema|checksum"):
        Storage(tmp_path)


def test_pre_acceptance_schema_is_preserved_and_rejected_without_guard(tmp_path):
    root = tmp_path / "v1"
    root.mkdir()
    path = root / DB_NAME
    migration = Path(storage.__file__).with_name("migrations") / "001_r1.sql"
    sql = migration.read_text(encoding="utf-8")
    with closing(connect(path, "rwc")) as db:
        db.executescript(sql)
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        db.execute("INSERT INTO schema_migrations VALUES (1, ?, ?)", (checksum, "2000-01-01T00:00:00Z"))
        db.execute("PRAGMA user_version=1")
    before = path.read_bytes()
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        Storage(root)
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        backup(root, tmp_path / "backups")
    assert path.read_bytes() == before


@pytest.mark.parametrize("failure", ["fetch", "exception", "cleanup"])
async def test_verifier_diagnostics_exclude_git_output_and_chained_exceptions(tmp_path, monkeypatch, caplog, failure):
    url_secret = "private-git-url-sentinel"
    output_secret = "raw-git-output-sentinel"
    outer_secret = "outer-exception-sentinel"
    inner_secret = "inner-traceback-sentinel"
    repo_url = f"https://{url_secret}@git.invalid/private"
    cfg = Config(token="test-token", data_dir=str(tmp_path), repo_path=repo_url, test_cmd="test")
    verifier = Verifier(repo_url, "", cfg.test_cmd, 30, work_root=str(tmp_path))

    def raised():
        try:
            raise OSError(inner_secret)
        except OSError as cause:
            raise RuntimeError(outer_secret) from cause

    def run(args, *unused):
        assert args[2] == repo_url
        command = args[3]
        if command == "worktree" and args[4] in {"remove", "prune"}:
            if failure == "cleanup":
                raised()
            return _Run(0, "", False)
        if command == "fetch":
            if failure == "exception":
                raised()
            return _Run(128, f"{output_secret} {repo_url}", False)
        if failure == "cleanup":
            if command == "rev-parse":
                return _Run(0, "a" * 40, False)
            assert command == "worktree" and args[4] == "add"
            Path(args[-2]).mkdir()
            return _Run(128, output_secret, False)
        assert command == "rev-parse"
        return _Run(1, "", False)

    monkeypatch.setattr(verifier, "_run", run)
    engine = Engine(cfg, verifier)
    live = json.loads(await engine.report_and_wait("report", "a" * 40))
    assert live["verdict"] == "continue"
    code = {"exception": "verifier_internal_error", "fetch": "git_resolve_failed",
            "cleanup": "git_worktree_add_failed"}[failure]
    assert f"code={code}" in live["next_instruction"]
    exported = tmp_path / "history.export.jsonl"
    export_history(tmp_path, exported)
    for secret in (url_secret, output_secret, outer_secret, inner_secret):
        assert secret not in caplog.text
        assert secret not in json.dumps(live)
        assert secret.encode() not in engine.storage.path.read_bytes()
        assert secret not in exported.read_text(encoding="utf-8")
    logs = [(r.levelname, r.diagnostic_code, r.verifier_phase) for r in caplog.records
            if r.name == "supervisor.verifier"]
    expected = {
        "fetch": [("WARNING", "git_fetch_failed", "git")],
        "exception": [("ERROR", "verifier_internal_error", "internal")],
        "cleanup": [("WARNING", "git_fetch_failed", "git"),
                    ("ERROR", "worktree_remove_error", "git"), ("ERROR", "worktree_prune_error", "git")],
    }
    assert logs == expected[failure]
    assert all(record.exc_info is None for record in caplog.records)


def test_storage_runbook_migration_commands(tmp_path):
    repository = Path(__file__).resolve().parents[1]
    source = repository / "src" / "backend"
    runbook = (repository / "deploy" / "R1_STORAGE_RUNBOOK.md").read_text(encoding="utf-8")
    commands = [shlex.split(line.strip()) for line in runbook.splitlines()
                if line.strip().startswith("python storage_admin.py migrate ")]
    assert commands
    staging, data = tmp_path / "staging", tmp_path / "cutover"
    for root in (staging, data):
        root.mkdir()
        state, row = legacy_files(root)
        write_legacy(root, {**state, "strong_day": "2000-01-01"},
                     {**row, "ts": "2000-01-01T07:00:00Z"})
    shell_vars = {"$STAGING_DATA_DIR": str(staging), "$DATA_DIR": str(data),
                  "$LEGACY_CUTOFF": "2000-01-01T17:05:00+07:00"}
    expected_checksums = {name: hashlib.sha256((data / name).read_bytes()).hexdigest()
                          for name in storage.LEGACY_NAMES}
    results = []
    statuses = ("dry_run_ok", "dry_run_ok", "imported", "already_imported")
    assert len(commands) == 3  # staging dry-run, live dry-run, apply
    for args, status in zip([*commands, commands[-1]], statuses, strict=True):
        command = [sys.executable, "-B", *[shell_vars.get(arg, arg) for arg in args[1:]]]
        result = subprocess.run(command, cwd=source, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stderr
        summary = json.loads(result.stdout)
        assert summary.pop("status") == status
        assert summary["source_checksums"] == expected_checksums
        assert summary["first_safe_utc_day"] == "2000-01-02"
        assert not (staging / DB_NAME).exists()
        assert (data / DB_NAME).exists() == (status in {"imported", "already_imported"})
        results.append(summary)
    assert all(summary == results[0] for summary in results)


async def test_no_transaction_during_external_io_and_secret_sentinel(tmp_path, monkeypatch, caplog):
    sentinel = "secret sentinel that regex alone cannot identify"
    cfg = Config(token="test-token", data_dir=str(tmp_path), repo_path=str(tmp_path),
                 llm_url="https://gateway.invalid", llm_key="test-llm-key",
                 notify_url="https://notify.invalid")
    verifier = Mock()
    engine = Engine(cfg, verifier)

    def probe(label):
        with closing(connect(engine.storage.path)) as db:
            # EXCLUSIVE also fails if an existing rollback-mode reader holds a snapshot.
            db.execute("BEGIN EXCLUSIVE")
            db.rollback()
        probes.append(label)

    def verify(commit):
        probe("verifier")
        return VerifyResult(status="fail", phase="test", log_tail=sentinel)

    def complete(*args):
        probe("llm")
        return llm.Reply(json.dumps({"verdict": "blocked", "assessment": sentinel,
                                     "next_instruction": ""}), sentinel, {})

    def notify(payload, *_):
        probe("webhook")
        assert engine.storage.recent()[-1]["verdict"] == "blocked"

    probes = []
    verifier.verify.side_effect = verify
    monkeypatch.setattr(llm, "complete", complete)
    monkeypatch.setattr(engine, "_notify", notify)
    result = json.loads(await engine.report_and_wait(sentinel, sentinel, sentinel))
    assert result["verdict"] == "blocked" and result["assessment"] == sentinel
    assert probes == ["verifier", "llm", "webhook"]
    dest = tmp_path / "history.export.jsonl"
    export_history(tmp_path, dest)
    assert sentinel.encode() not in engine.storage.path.read_bytes()
    assert sentinel not in dest.read_text(encoding="utf-8") + caplog.text
