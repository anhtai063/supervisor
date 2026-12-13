"""Read a stopped R7 snapshot for offline import. No upgrade or recovery."""
from contextlib import closing
from datetime import date
from hashlib import sha256
import json
import sqlite3

from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize, user_tables, validate_contents


def _layout(db):
    return {name: list(db.execute(
        "SELECT name, type, pk FROM pragma_table_info(?) ORDER BY cid", (name,),
    )) for name in sorted(user_tables(db))}


def read_snapshot(path):
    if any(path.with_name(path.name + suffix).exists() for suffix in ("-journal", "-wal", "-shm")):
        raise StorageError("provide a clean, offline SQLite copy")
    with closing(sqlite3.connect(":memory:")) as canonical:
        initialize(canonical)
        expected = _layout(canonical)
    with closing(connect(path, "ro")) as db:
        db.execute("BEGIN")
        validate_contents(db)
        layout = _layout(db)
        tables = {}
        for table, columns in expected.items():
            if [tuple(c) for c in layout[table]] != columns:
                raise StorageError("unexpected SQLite table layout")
            keys = sorted((pk, name) for name, _, pk in columns if pk)
            order = ", ".join(f'"{name}"' for _, name in keys)
            tables[table] = [dict(row) for row in db.execute(f'SELECT * FROM "{table}" ORDER BY {order}')]
    if [row["id"] for row in tables["workflows"]] != [1]:
        raise StorageError("expected one legacy workflow with ID 1")
    if (any(row["owner"] is not None for row in tables["request_queue"])
            or any(row["state"] not in ("finalized", "reconcile") for row in tables["requests"])
            or any(row["state"] == "pending" for row in tables["decision_queue"])
            or any(row["state"] in ("pending", "sending") for row in tables["notification_outbox"])
            or any(row["outcome"] in ("reserved", "dispatching") for row in tables["llm_attempts"])):
        raise StorageError("reconcile outstanding work before importing")
    archive = json.dumps(tables, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return tables, archive, sha256(archive).digest()


def require_safe_budget_day(tables, today: date):
    for row in tables["legacy_imports"]:
        cutoff = row["first_safe_utc_day"]
        if not cutoff or date.fromisoformat(cutoff) > today:
            raise StorageError("legacy quota cutoff is not safe yet")
