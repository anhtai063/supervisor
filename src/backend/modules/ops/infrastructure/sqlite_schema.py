"""SQLite source schema for offline PostgreSQL migration and rollback rehearsal."""
from __future__ import annotations

import hashlib
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

VERSION = 10
BUSY_MS = 1000
# Normalize checkout line endings so the same migration has the same checksum on both hosts.
_MIGRATION_DIR = Path(__file__).with_name("migrations")
_MIGRATIONS = tuple((_MIGRATION_DIR / name).read_text(encoding="utf-8")
                    for name in ("001_r1.sql", "002_cutover_guard.sql", "003_request_registry.sql",
                                 "004_execution_queue.sql", "005_notification_outbox.sql",
                                 "006_task_manifest.sql", "007_coverage_evidence.sql",
                                 "008_llm_attempt_ledger.sql", "009_decision_queue.sql",
                                 "010_decision_context.sql"))
_CHECKSUMS = [(version, hashlib.sha256(sql.encode("utf-8")).hexdigest())
              for version, sql in enumerate(_MIGRATIONS, 1)]
_R1_TABLES = {"schema_migrations", "repositories", "workflows", "sessions", "rounds",
              "legacy_imports", "llm_budget_days"}
_TABLES = {2: _R1_TABLES}
for _version, _added in enumerate((
    {"requests"}, {"request_queue"}, {"notification_outbox"}, {"task_manifests", "manifest_tasks"},
    {"coverage_evidence"}, {"llm_attempts"}, {"decision_queue"},
    set(),
), start=3):
    _TABLES[_version] = _TABLES[_version - 1] | _added


class StorageError(RuntimeError):
    """Stable operator-facing errors without SQL parameters or untrusted input."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def publish_new(staged: Path, destination: Path) -> None:
    """Publish a completed file on the same filesystem without replacing authority."""
    if os.name == "nt":
        staged.rename(destination)  # Windows rename refuses to replace the destination.
    else:
        destination.hardlink_to(staged)
        fd = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _open_sqlite(path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True,
                         isolation_level=None, timeout=BUSY_MS / 1000)


def connect(path: Path, mode: str = "rw") -> sqlite3.Connection:
    return _configure(_open_sqlite(path, mode))


def _configure(db: sqlite3.Connection) -> sqlite3.Connection:
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise StorageError("unsupported SQLite journal mode")
        return db
    except BaseException:
        db.close()
        raise


def user_tables(db: sqlite3.Connection) -> set[str]:
    return {row[0] for row in db.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )}


def validate_schema(db: sqlite3.Connection, *, version: int = VERSION) -> None:
    if (version not in _TABLES or
            db.execute("PRAGMA user_version").fetchone()[0] != version or user_tables(db) != _TABLES[version]):
        raise StorageError("incompatible SQLite schema")
    rows = [tuple(row) for row in db.execute(
        "SELECT version, checksum FROM schema_migrations ORDER BY version"
    )]
    if rows != _CHECKSUMS[:version]:
        raise StorageError("SQLite migration checksum mismatch")


def validate_contents(db: sqlite3.Connection, *, version: int = VERSION) -> None:
    validate_schema(db, version=version)
    if [row[0] for row in db.execute("PRAGMA integrity_check")] != ["ok"]:
        raise StorageError("SQLite integrity_check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise StorageError("SQLite foreign_key_check failed")


def _apply_migrations(db: sqlite3.Connection, previous: int) -> None:
    for version in range(previous + 1, VERSION + 1):
        statement = ""
        for line in _MIGRATIONS[version - 1].splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ""
        if statement.strip():
            raise StorageError("incomplete SQLite migration")
        db.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                   (version, _CHECKSUMS[version - 1][1], utc_now()))
    db.execute(f"PRAGMA user_version={VERSION}")


def initialize(db: sqlite3.Connection) -> None:
    if not db.execute("PRAGMA user_version").fetchone()[0] and not user_tables(db):
        _apply_migrations(db, 0)
    validate_schema(db)
