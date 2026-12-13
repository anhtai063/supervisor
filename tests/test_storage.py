from argparse import Namespace
import hashlib
import json
import shlex
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.ops.infrastructure import sqlite_pg_rehearsal as rehearsal, sqlite_schema as storage
from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize, validate_contents
from modules.ops.infrastructure.sqlite_snapshot import read_snapshot, require_safe_budget_day
from modules.project.infrastructure.project_budget import ProjectBudget
from modules.project.domain.registration import ProjectRegistration
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.bootstrap.infrastructure.process_execution import build_process_execution
from modules.verification.application.execution import CommandResult
from modules.verification.application.verifier import Verifier, VerifyResult
from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
from tests.test_management_api import schema_dsn
from tools import import_legacy

DB_NAME = "offline.sqlite3"


@pytest.fixture
def source(tmp_path):
    path = tmp_path / DB_NAME
    with closing(connect(path, "rwc")) as db:
        initialize(db)
        db.execute("INSERT INTO sessions VALUES (1,1,1,NULL,0,0,1)")
        db.execute("INSERT INTO rounds VALUES (1,1,1,1,'write','done','{}','live')")
    return path


@pytest.fixture
def target(schema_dsn):
    args = Namespace(project=uuid4(), workflow=uuid4(), remote="https://example.org/repo.git")
    registry = ProjectRegistry(schema_dsn)
    migrate_postgres(schema_dsn)
    registry.register(ProjectRegistration(
        args.project, "storage", "Storage", "", args.remote, "main",
    ), args.workflow)
    return args


@pytest.fixture
def scope(target):
    return target.project, target.workflow


@pytest.fixture
def mirror(source, schema_dsn):
    name = f"mp60_rehearsal_{uuid4().hex}"
    try:
        rehearsal.import_copy(source, schema_dsn, name)
        yield name
    finally:
        with psycopg.connect(schema_dsn) as db:
            db.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))


def claim_round(store, scope, key="r1"):
    store.register(*scope, key, "a" * 64)
    claim = store.claim(*scope, key, uuid4())
    assert claim is not None
    return claim


def test_atomic_finalize_and_restart(source, scope, schema_dsn):
    store = ManagedReportStorage(schema_dsn)
    first = claim_round(store, scope)
    assert store.finalize(first, {"verdict": "continue"}, signature="b" * 40, same_count=1)
    assert store.session_counters(*scope) == (1, "b" * 40, 1)
    second = claim_round(store, scope, "r2")
    assert store.finalize(second, {"verdict": "done"})
    restarted = ManagedReportStorage(schema_dsn)
    assert [restarted.status(*scope, key).response["verdict"] for key in ("r1", "r2")] == ["continue", "done"]
    assert restarted.session_counters(*scope) == (0, None, 0)
    with closing(connect(source, "ro")) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 2
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 1000


def test_restart_after_process_exit_preserves_committed_verdict(source):
    backend = Path(__file__).resolve().parents[1] / "src" / "backend"
    script = """
import os
import sys
from pathlib import Path
from modules.ops.infrastructure.sqlite_schema import connect

db = connect(Path(sys.argv[1]))
db.execute("PRAGMA cache_size=1")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE rounds SET history_json=?", ("uncommitted" * 20000,))
os._exit(53)
"""
    result = subprocess.run([sys.executable, "-c", script, str(source)], cwd=backend, check=False)
    assert result.returncode == 53
    assert source.with_name(DB_NAME + "-journal").exists()
    with pytest.raises(StorageError, match="offline"):
        read_snapshot(source)
    # Only the source owner can recover a hot journal, never the importer.
    with closing(connect(source)) as db:
        assert tuple(db.execute("SELECT verdict, history_json FROM rounds").fetchone()) == ("done", "{}")
    assert read_snapshot(source)[0]["rounds"][0]["verdict"] == "done"


@pytest.mark.parametrize("checkpoint", ["before_commit", "before_publish", "after_publish"])
def test_initialization_survives_process_exit(tmp_path, checkpoint):
    script = """
import os
import sys
from pathlib import Path
from modules.ops.infrastructure import sqlite_schema as storage

root, checkpoint = Path(sys.argv[1]), sys.argv[2]
staged = root / "staged"
db = storage.connect(staged, "rwc")
db.execute("BEGIN IMMEDIATE")
storage.initialize(db)
if checkpoint == "before_commit":
    os._exit(51)
db.commit()
db.close()
if checkpoint == "after_publish":
    storage.publish_new(staged, root / "published")
os._exit(51)
"""
    backend = Path(__file__).resolve().parents[1] / "src" / "backend"
    args = [sys.executable, "-B", "-c", script, str(tmp_path), checkpoint]
    assert subprocess.run(args, cwd=backend, check=False).returncode == 51
    authority = tmp_path / "published"
    assert authority.exists() == (checkpoint == "after_publish")
    if authority.exists():
        assert read_snapshot(authority)[0]["rounds"] == []
    else:
        assert (tmp_path / "staged").exists()


def test_competing_initializers_keep_winning_authority(tmp_path, source):
    barrier = Barrier(2)
    target = tmp_path / "published"

    def competing(number):
        staged = tmp_path / str(number)
        staged.write_bytes(source.read_bytes())
        with closing(connect(staged)) as db:
            db.execute("INSERT INTO llm_budget_days VALUES ('2026-01-01',?)", (number,))
        barrier.wait(timeout=5)
        try:
            storage.publish_new(staged, target)
        except FileExistsError:
            return None
        return number

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(competing, [1, 2]))
    assert results.count(None) == 1
    winner = next(n for n in results if n is not None)
    assert read_snapshot(target)[0]["llm_budget_days"][0]["calls"] == winner


def test_startup_revalidates_after_staging_hardlink_is_removed(tmp_path, source):
    staged = tmp_path / "staged"
    staged.hardlink_to(source)
    snapshot = read_snapshot(staged)
    staged.unlink()
    assert read_snapshot(source) == snapshot


@pytest.mark.parametrize("contents", [b"", b"unrecognized database"])
def test_unknown_authority_is_preserved(tmp_path, contents):
    authority = tmp_path / DB_NAME
    authority.write_bytes(contents)
    with pytest.raises((StorageError, sqlite3.DatabaseError)):
        read_snapshot(authority)
    assert authority.read_bytes() == contents


def test_initialization_refuses_unmigrated_legacy(tmp_path):
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    with pytest.raises(sqlite3.OperationalError):
        read_snapshot(tmp_path / DB_NAME)
    assert not (tmp_path / DB_NAME).exists()
    assert (tmp_path / "state.json").read_bytes() == b"{}"


def test_rollback_after_round_insert_on_disk_full(scope, schema_dsn):
    store = ManagedReportStorage(schema_dsn)
    claim = claim_round(store, scope)
    with psycopg.connect(schema_dsn) as db:
        db.execute("""CREATE FUNCTION fail_streak() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'disk full' USING ERRCODE = '53100';
            END; $$""")
        db.execute("CREATE TRIGGER full_disk BEFORE UPDATE ON project_workflows "
                   "FOR EACH ROW EXECUTE FUNCTION fail_streak()")
    with pytest.raises(psycopg.errors.DiskFull):
        store.finalize(claim, {"verdict": "continue"}, signature="b" * 40, same_count=1)
    reopened = ManagedReportStorage(schema_dsn)
    assert reopened.status(*scope, "r1").state == "running"
    assert reopened.status(*scope, "r1").response is None
    assert reopened.session_counters(*scope) == (1, None, 0)


@pytest.mark.parametrize("durable", [False, True])
def test_commit_failure_and_reconciliation(scope, schema_dsn, monkeypatch, durable):
    store = ManagedReportStorage(schema_dsn)
    claim = claim_round(store, scope)
    original = psycopg.Connection.commit

    def uncertain(db):
        if durable:
            original(db)
        raise psycopg.OperationalError("ambiguous commit")

    with monkeypatch.context() as patch:
        patch.setattr(psycopg.Connection, "commit", uncertain)
        with pytest.raises(psycopg.OperationalError, match="ambiguous commit"):
            store.finalize(claim, {"verdict": "done"})
    reopened = ManagedReportStorage(schema_dsn)
    assert reopened.reconcile_startup() == int(not durable)
    result = reopened.status(*scope, "r1")
    assert result.state == ("finalized" if durable else "interrupted")
    assert result.response == ({"verdict": "done"} if durable else None)
    assert not reopened.finalize(claim, {"verdict": "continue"})


def test_ambiguous_commit_with_unavailable_probe_fails_closed(scope, schema_dsn, monkeypatch):
    store = ManagedReportStorage(schema_dsn)
    claim = claim_round(store, scope)
    with monkeypatch.context() as patch:
        patch.setattr(psycopg, "connect", Mock(side_effect=psycopg.OperationalError("probe unavailable")))
        with pytest.raises(psycopg.OperationalError, match="probe unavailable"):
            store.finalize(claim, {"verdict": "done"})
        with pytest.raises(psycopg.OperationalError, match="probe unavailable"):
            store.status(*scope, "r1")
    assert store.status(*scope, "r1").response is None


def test_sqlite_busy_is_bounded(source):
    with closing(connect(source)) as blocker:
        blocker.execute("BEGIN EXCLUSIVE")
        start = time.monotonic()
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            with closing(connect(source, "ro")) as reader:
                validate_contents(reader)
        assert 0.5 < time.monotonic() - start < 5
    assert read_snapshot(source)[0]["rounds"][0]["verdict"] == "done"


def test_concurrent_stale_revision_rejected(scope, schema_dsn):
    store = ManagedReportStorage(schema_dsn)
    claim = claim_round(store, scope)
    barrier = Barrier(2)

    def writer():
        barrier.wait(timeout=5)
        return store.finalize(claim, {"verdict": "continue"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(writer) for _ in range(2)]
        assert sorted(future.result() for future in futures) == [False, True]
    assert store.session_counters(*scope) == (1, None, 0)


def test_budget_concurrent_and_utc_boundary(scope, schema_dsn):
    project, _ = scope
    budget = ProjectBudget(schema_dsn)
    with psycopg.connect(schema_dsn) as db:
        db.execute("INSERT INTO project_budget_days (project_id, utc_day, used) "
                   "VALUES (%s, (statement_timestamp() AT TIME ZONE 'UTC')::date - 1, 2)", (project,))
    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(lambda _: budget.reserve(project, 2), range(5)))
    assert sum(outcomes) == 2
    assert not ProjectBudget(schema_dsn).reserve(project, 2)
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT used FROM project_budget_days WHERE project_id=%s ORDER BY utc_day",
                          (project,)).fetchall() == [(2,), (2,)]


def add_cutoff(source, cutoff="2026-12-04T07:45:00+07:00", safe="2026-12-05", calls=7):
    with closing(connect(source)) as db:
        db.execute("INSERT INTO legacy_imports VALUES ('legacy','state','history',1,'stamp',?,?,?,?)",
                   (cutoff, safe, "2026-12-04", calls))


def test_cutover_does_not_regrant_quota_after_local_rollover(source):
    add_cutoff(source, "2026-12-04T01:05:00+07:00", "2026-12-04", 1)
    tables, _, _ = read_snapshot(source)
    with pytest.raises(StorageError, match="quota"):
        require_safe_budget_day(tables, date(2026, 12, 3))


def test_matching_watermark_does_not_hide_repeat_counter_mismatch(source, target, scope, schema_dsn):
    store = ManagedReportStorage(schema_dsn)
    assert store.set_stop(*scope, True)
    with psycopg.connect(schema_dsn) as db:
        db.execute("UPDATE project_workflows SET last_signature=%s, same_error_count=1", ("a" * 40,))
    with pytest.raises(ValueError, match="fresh"):
        import_legacy.apply(schema_dsn, target, *read_snapshot(source))
    assert store.session_counters(*scope) == (0, "a" * 40, 1)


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
def test_repeat_counter_matches_legacy_rules(source, target, scope, schema_dsn, sequence, expected):
    # SQLite already contains the authoritative streak. Only open sessions carry it forward.
    terminal = {"stop", "self_reported", "max_rounds", "repeat_error", "llm_block"}
    sig, count = expected
    signature = sig * 40 if sig else None
    is_open = sequence[-1] not in terminal
    with closing(connect(source)) as db:
        db.execute("UPDATE sessions SET last_round=?, last_signature=?, same_count=?, is_open=?",
                   (len(sequence), signature, count, is_open))
        db.execute("DELETE FROM rounds")
        for number, item in enumerate(sequence, 1):
            verdict = "blocked" if item in terminal else "continue"
            db.execute("INSERT INTO rounds VALUES (?,1,1,?,NULL,?,?,'live')",
                       (number, number, verdict, json.dumps({"rule": item})))
    store = ManagedReportStorage(schema_dsn)
    assert store.set_stop(*scope, True)
    assert import_legacy.apply(schema_dsn, target, *read_snapshot(source)) == "imported_stopped"
    expected_state = (len(sequence), signature, count) if is_open else (0, None, 0)
    assert store.session_counters(*scope) == expected_state


@pytest.mark.parametrize(("sig", "count", "evidence"), [
    ("a", 1, "valid"), ("a", 3, "valid"), ("b", 2, "valid"),
    ("a", 2, "missing_signature"), ("a", 2, "unknown_skip"),
])
def test_repeat_counter_discrepancies_block_cutover(source, target, scope, schema_dsn, sig, count, evidence):
    store = ManagedReportStorage(schema_dsn)
    assert store.set_stop(*scope, True)
    with closing(connect(source)) as db:
        db.execute("UPDATE sessions SET last_signature=?, same_count=2, is_open=1", ("a" * 40,))
    assert import_legacy.apply(schema_dsn, target, *read_snapshot(source)) == "imported_stopped"
    with closing(connect(source)) as db:
        db.execute("UPDATE sessions SET last_signature=?, same_count=?", (sig * 40, count))
        if evidence != "valid":
            db.execute("UPDATE rounds SET history_json=?", (json.dumps({"reason": evidence}),))
    with pytest.raises(ValueError, match="different or damaged"):
        import_legacy.apply(schema_dsn, target, *read_snapshot(source))
    assert store.session_counters(*scope) == (1, "a" * 40, 2)


def test_legacy_migration_dry_run_apply_repeat_and_protected_budget(source, target, scope, schema_dsn):
    add_cutoff(source, "2000-01-01T00:01:00Z", "2000-01-02")
    with closing(connect(source)) as db:
        db.execute("INSERT INTO llm_budget_days VALUES ('2000-01-01',7)")
    original = source.read_bytes()
    dry = read_snapshot(source)
    assert len(dry[2]) == 32 and len(dry[0]["rounds"]) == 1
    store = ManagedReportStorage(schema_dsn)
    assert store.set_stop(*scope, True)
    assert import_legacy.apply(schema_dsn, target, *dry) == "imported_stopped"
    assert import_legacy.apply(schema_dsn, target, *read_snapshot(source)) == "already_imported"
    assert original == source.read_bytes()
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT utc_day, used FROM project_budget_days").fetchall() == [(date(2000, 1, 1), 7)]
    with closing(connect(source)) as db:
        db.execute("UPDATE legacy_imports SET legacy_cutoff='2000-01-01T00:02:00Z'")
    with pytest.raises(ValueError, match="different or damaged"):
        import_legacy.apply(schema_dsn, target, *read_snapshot(source))


@pytest.mark.parametrize(("cutoff", "first_safe"), [
    ("2026-12-04T23:59:59Z", "2026-12-05"),
    ("2026-12-05T00:00:00+00:00", "2026-12-05"),
    ("2026-12-05T00:00:00.000001Z", "2026-12-06"),
    ("2026-12-05T05:45:00+05:45", "2026-12-05"),
    ("2026-12-04T20:30:00-03:30", "2026-12-05"),
])
@pytest.mark.parametrize("calls", [0, 7, 11])
def test_guard_opens_only_at_verified_utc_boundary(source, cutoff, first_safe, calls):
    add_cutoff(source, cutoff, first_safe, calls)
    tables, _, _ = read_snapshot(source)
    row, = tables["legacy_imports"]
    assert row["legacy_calls"] == calls and row["legacy_cutoff"] == cutoff
    safe = date.fromisoformat(first_safe)
    with pytest.raises(StorageError, match="quota"):
        require_safe_budget_day(tables, safe - timedelta(days=1))
    require_safe_budget_day(tables, safe)


@pytest.mark.parametrize("missing", ["utc_day", "calls", None])
def test_budget_field_pair_validation(source, missing):
    with closing(connect(source)) as db:
        if missing:
            column = "day" if missing == "utc_day" else "calls"
            db.execute(f"ALTER TABLE llm_budget_days DROP COLUMN {column}" if column == "calls"
                       else "ALTER TABLE llm_budget_days RENAME COLUMN day TO wrong_name")
            with pytest.raises(StorageError, match="layout"):
                read_snapshot(source)
        else:
            assert read_snapshot(source)[0]["llm_budget_days"] == []


@pytest.mark.parametrize(("field", "value"), [
    ("day", "2026-02-30"), ("day", "bad"), ("day", ""), ("calls", -1),
    ("calls", "not-numeric"), ("calls", 2**63),
])
def test_invalid_legacy_budget_is_rejected(source, target, scope, schema_dsn, field, value):
    store = ManagedReportStorage(schema_dsn)
    assert store.set_stop(*scope, True)
    with closing(connect(source)) as db:
        if field == "calls" and isinstance(value, int):
            with pytest.raises((sqlite3.IntegrityError, OverflowError)):
                db.execute("INSERT INTO llm_budget_days VALUES ('2000-01-01',?)", (value,))
            return
        db.execute("INSERT INTO llm_budget_days VALUES (?,?)",
                   (value if field == "day" else "2000-01-01", value if field == "calls" else 1))
    with pytest.raises(psycopg.DataError):
        import_legacy.apply(schema_dsn, target, *read_snapshot(source))
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT count(*) FROM project_budget_days").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM sqlite_cutovers").fetchone() == (0,)


@pytest.mark.parametrize("cutoff", [
    None, "", "2026-12-04T12:00:00", "2026-12-04T12:00:00-00:00", "2026-12-04T12:00:00+07:99",
    "2026-12-04T00:00:00Z", "2026-12-03T23:00:00Z", "2026-12-11T00:00:00Z",
])
def test_unverified_cutoff_fails_closed(source, cutoff):
    add_cutoff(source, safe=cutoff)
    with pytest.raises((StorageError, ValueError)):
        require_safe_budget_day(read_snapshot(source)[0], date(2026, 12, 10))


def test_guard_uses_existing_fallback_without_calling_gateway(source, target, schema_dsn, monkeypatch):
    add_cutoff(source, safe="9999-12-31")
    write = Mock()
    monkeypatch.setattr(import_legacy, "import_requests", write)
    with pytest.raises(StorageError, match="quota"):
        import_legacy.apply(schema_dsn, target, *read_snapshot(source))
    write.assert_not_called()


@pytest.mark.parametrize(("variant", "message"), [
    ("malformed", "layout"), ("duplicate", "schema"), ("gap", "checksum"),
    ("watermark", "workflow"), ("budget", "layout"), ("missing", "schema"),
])
def test_legacy_inconsistencies_block_cutover(source, variant, message):
    mutations = {
        "malformed": "ALTER TABLE rounds ADD COLUMN extra TEXT",
        "duplicate": "CREATE TABLE duplicate AS SELECT * FROM rounds",
        "gap": "DELETE FROM schema_migrations WHERE version=2",
        "watermark": "INSERT INTO workflows VALUES (2,1,'other')",
        "budget": "ALTER TABLE llm_budget_days ADD COLUMN extra INTEGER",
        "missing": "DROP TABLE llm_budget_days",
    }
    with closing(connect(source)) as db:
        db.execute(mutations[variant])
    before = source.read_bytes()
    with pytest.raises(StorageError, match=message):
        read_snapshot(source)
    assert source.read_bytes() == before


def test_jsonl_export_snapshot_and_show_history(source):
    history = {"rule": "all_done", "verdict": "done"}
    with closing(connect(source)) as db:
        db.execute("UPDATE rounds SET history_json=?", (json.dumps(history),))
    tables, archive, digest = read_snapshot(source)
    assert json.loads(archive) == tables
    assert hashlib.sha256(archive).digest() == digest
    assert json.loads(tables["rounds"][0]["history_json"]) == history


def test_backup_restore_and_retention(source, tmp_path, schema_dsn, mirror):
    original = read_snapshot(source)
    for copy in ("first", "second"):
        restored = tmp_path / copy
        rehearsal.restore_copy(restored, schema_dsn, mirror)
        assert read_snapshot(restored) == original
    assert read_snapshot(tmp_path / "first") == original
    assert read_snapshot(source) == original


def test_backup_reports_uncertain_publication_when_parent_sync_fails(source, tmp_path, schema_dsn, mirror, monkeypatch):
    restored = tmp_path / "restored"
    publish = storage.publish_new

    def uncertain(staged, destination):
        publish(staged, destination)
        raise OSError("publication uncertain")

    monkeypatch.setattr(storage, "publish_new", uncertain)
    with pytest.raises(OSError, match="publication uncertain"):
        rehearsal.restore_copy(restored, schema_dsn, mirror)
    assert read_snapshot(restored) == read_snapshot(source)


def test_backup_publication_order(source, tmp_path, schema_dsn, mirror, monkeypatch):
    restored = tmp_path / "restored"
    events = []
    validate, publish = rehearsal.validate_contents, storage.publish_new

    def checked(db):
        validate(db)
        events.append("validate")

    def publish_checked(staged, destination):
        assert not destination.exists()
        assert read_snapshot(staged) == read_snapshot(source)
        events.append("publish")
        publish(staged, destination)

    monkeypatch.setattr(rehearsal, "validate_contents", checked)
    monkeypatch.setattr(storage, "publish_new", publish_checked)
    rehearsal.restore_copy(restored, schema_dsn, mirror)
    assert events == ["validate", "publish"]


@pytest.mark.parametrize("failure", ["connect", "initialize", "validate_contents", "publish_new"])
def test_backup_failure_preserves_previous_snapshot(source, tmp_path, schema_dsn, mirror, monkeypatch, failure):
    before = source.read_bytes()
    previous, restored = tmp_path / "previous", tmp_path / "restored"
    rehearsal.restore_copy(previous, schema_dsn, mirror)
    original = previous.read_bytes()
    owner = storage if failure == "publish_new" else rehearsal
    monkeypatch.setattr(owner, failure, Mock(side_effect=OSError("publication failed")))
    with pytest.raises(OSError, match="publication failed"):
        rehearsal.restore_copy(restored, schema_dsn, mirror)
    assert previous.read_bytes() == original and source.read_bytes() == before
    assert not restored.exists()


def test_backup_publish_refuses_existing_snapshot_even_if_empty(tmp_path, schema_dsn, mirror):
    restored = tmp_path / "restored"
    restored.touch()
    with pytest.raises(FileExistsError):
        rehearsal.restore_copy(restored, schema_dsn, mirror)
    assert restored.read_bytes() == b""


@pytest.mark.parametrize("checkpoint", ["before_publish", "after_publish"])
def test_backup_crash_keeps_last_good_and_quarantines_incomplete(source, tmp_path, schema_dsn, mirror, checkpoint):
    script = """
import os
import sys
from pathlib import Path
from modules.ops.infrastructure import sqlite_schema as storage, sqlite_pg_rehearsal as rehearsal

publish = storage.publish_new
def stop(staged, destination):
    if sys.argv[3] == "after_publish":
        publish(staged, destination)
    os._exit(51)
storage.publish_new = stop
rehearsal.restore_copy(Path(sys.argv[1]), os.environ["TEST_PROJECT_REGISTRY_POSTGRES_DSN"], sys.argv[2])
"""
    import os
    previous = source.read_bytes()
    backend = Path(__file__).resolve().parents[1] / "src" / "backend"
    restored = tmp_path / "restored"
    args = [sys.executable, "-B", "-c", script, str(restored), mirror, checkpoint]
    env = {**os.environ, "TEST_PROJECT_REGISTRY_POSTGRES_DSN": schema_dsn}
    assert subprocess.run(args, cwd=backend, env=env, check=False).returncode == 51
    assert source.read_bytes() == previous
    assert restored.exists() == (checkpoint == "after_publish")
    if restored.exists():
        assert read_snapshot(restored) == read_snapshot(source)


def test_online_backup_stays_consistent_with_concurrent_writer(source, tmp_path, schema_dsn, mirror):
    # Rollback copies are immutable, even when the original database has been reopened.
    original = read_snapshot(source)
    with closing(connect(source)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE rounds SET history_json='[]'")
        with pytest.raises(StorageError, match="offline"):
            read_snapshot(source)
        restored = tmp_path / "restored"
        rehearsal.restore_copy(restored, schema_dsn, mirror)
        db.commit()
    assert read_snapshot(restored) == original
    assert read_snapshot(source) != original


def test_restore_rejects_checksum_failure(source, tmp_path, schema_dsn, mirror):
    destination = tmp_path / "restored"
    before = source.read_bytes()
    with psycopg.connect(schema_dsn) as db:
        db.execute(sql.SQL("UPDATE {} SET digest='invalid'").format(sql.Identifier(mirror, "rehearsal_snapshot")))
    with pytest.raises(StorageError, match="integrity"):
        rehearsal.restore_copy(destination, schema_dsn, mirror)
    assert not destination.exists() and source.read_bytes() == before


@pytest.mark.parametrize("mismatch", ["version", "checksum"])
def test_schema_mismatch_refuses_startup(source, mismatch):
    with closing(connect(source)) as db:
        db.execute("PRAGMA user_version=99" if mismatch == "version" else
                   "UPDATE schema_migrations SET checksum='wrong'")
    before = source.read_bytes()
    with pytest.raises(StorageError, match="schema|checksum"):
        read_snapshot(source)
    assert source.read_bytes() == before


def test_pre_acceptance_schema_is_preserved_and_rejected_without_guard(tmp_path):
    path = tmp_path / DB_NAME
    migration = Path(storage.__file__).with_name("migrations") / "001_r1.sql"
    statement = migration.read_text(encoding="utf-8")
    with closing(connect(path, "rwc")) as db:
        db.executescript(statement)
        checksum = hashlib.sha256(statement.encode("utf-8")).hexdigest()
        db.execute("INSERT INTO schema_migrations VALUES (1, ?, ?)", (checksum, "2000-01-01T00:00:00Z"))
        db.execute("PRAGMA user_version=1")
    before = path.read_bytes()
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        read_snapshot(path)
    with pytest.raises(StorageError, match="incompatible SQLite schema"):
        rehearsal.import_copy(path, "", "mp60_rehearsal_old")
    assert path.read_bytes() == before


@pytest.mark.parametrize("failure", ["fetch", "exception", "cleanup"])
async def test_verifier_diagnostics_exclude_git_output_and_chained_exceptions(tmp_path, monkeypatch, caplog, failure, schema_dsn, target):
    url_secret = "private-git-url-sentinel"
    output_secret = "raw-git-output-sentinel"
    outer_secret = "outer-exception-sentinel"
    inner_secret = "inner-traceback-sentinel"
    repo_url = f"https://{url_secret}@git.invalid/private"
    verifier = Verifier(repo_url, "", "test", 30, work_root=str(tmp_path), execution_factory=build_process_execution)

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
            return CommandResult(0, "", False)
        if command == "fetch":
            if failure == "exception":
                raised()
            return CommandResult(128, f"{output_secret} {repo_url}", False)
        if failure == "cleanup":
            if command == "rev-parse":
                return CommandResult(0, "a" * 40, False)
            assert command == "worktree" and args[4] == "add"
            Path(args[-2]).mkdir()
            return CommandResult(128, output_secret, False)
        assert command == "rev-parse"
        return CommandResult(1, "", False)

    monkeypatch.setattr(verifier, "_run", run)
    live = await managed_report(schema_dsn, target, verifier, "report")
    assert live["verdict"] == "continue"
    code = {"exception": "verifier_internal_error", "fetch": "git_resolve_failed",
            "cleanup": "git_worktree_add_failed"}[failure]
    assert f"code={code}" in live["next_instruction"]
    with psycopg.connect(schema_dsn) as db:
        stored, = db.execute("SELECT to_jsonb(r)::text FROM managed_report_requests r").fetchone()
    for secret in (url_secret, output_secret, outer_secret, inner_secret):
        assert secret not in caplog.text
        assert secret not in json.dumps(live)
        assert secret not in stored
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


def test_storage_runbook_migration_commands(source, target, scope, schema_dsn, monkeypatch, capsys):
    runbook = Path(__file__).resolve().parents[1] / "deploy" / "managed-cutover.md"
    commands = [shlex.split(line) for line in runbook.read_text(encoding="utf-8").replace("\\\n", " ").splitlines()
                if line.startswith("python tools/import_legacy.py ")]
    assert commands
    original = source.read_bytes()
    monkeypatch.delenv("SUPERVISOR_POSTGRES_DSN", raising=False)
    monkeypatch.setattr(sys, "argv", ["tools/import_legacy.py", str(source)])
    import_legacy.main()
    dry = json.loads(capsys.readouterr().out)
    assert dry["status"] == "offline_snapshot"
    assert dry["sha256"] == hashlib.sha256(read_snapshot(source)[1]).hexdigest()
    monkeypatch.setenv("SUPERVISOR_POSTGRES_DSN", schema_dsn)
    assert ManagedReportStorage(schema_dsn).set_stop(*scope, True)
    values = {"PATH_TO_COPY": str(source), "PROJECT_UUID": str(target.project),
              "WORKFLOW_UUID": str(target.workflow), "SOURCE_SHA256": dry["sha256"],
              "https://example.org/team/project.git": target.remote}
    for status in ("imported_stopped", "already_imported"):
        monkeypatch.setattr(sys, "argv", [values.get(word, word) for word in commands[0][1:]])
        import_legacy.main()
        assert json.loads(capsys.readouterr().out) == {**dry, "status": status}
        assert source.read_bytes() == original


async def managed_report(schema_dsn, target, verifier, summary, output=""):
    from modules.project.application.project_routing import ProjectWorkflow
    from modules.workflow.application.managed_workflow import ManagedWorkflowOperations, WorkflowExecution

    project = ProjectRegistration(target.project, "storage", "Storage", "", target.remote, "main")
    context = ProjectWorkflow(project, target.workflow)
    scope = target.project, target.workflow
    store = ManagedReportStorage(schema_dsn)
    operations = ManagedWorkflowOperations(store, {scope: WorkflowExecution(verifier, None, 0, 0)})
    live = await operations.report_and_wait(context, "r1", summary, "a" * 40, output,
                                              task_id=None, manifest_revision=None)
    assert store.status(*scope, "r1").response == live
    assert (await operations.get_report_status(context, "r1"))["result"] == live
    return live


async def test_no_transaction_during_external_io_and_secret_sentinel(schema_dsn, target, caplog):
    sentinel = "secret sentinel that regex alone cannot identify"
    verifier = Mock()

    def verify(commit):
        with psycopg.connect(schema_dsn) as db:
            db.execute("LOCK TABLE project_workflows, managed_report_requests IN ACCESS EXCLUSIVE MODE NOWAIT")
        return VerifyResult(status="fail", phase="test", log_tail=sentinel, resolved_commit=commit)

    verifier.verify.side_effect = verify
    result = await managed_report(schema_dsn, target, verifier, sentinel, sentinel)
    verifier.verify.assert_called_once_with("a" * 40)
    assert result["verdict"] == "continue"
    with psycopg.connect(schema_dsn) as db:
        row, = db.execute("SELECT to_jsonb(r)::text FROM managed_report_requests r").fetchone()
    assert sentinel not in row + json.dumps(result) + caplog.text
