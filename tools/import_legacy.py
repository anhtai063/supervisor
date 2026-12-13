"""Inspect or import an offline SQLite snapshot into a stopped PostgreSQL workflow."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from uuid import UUID

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "backend"))

from modules.ops.infrastructure.sqlite_snapshot import read_snapshot, require_safe_budget_day
from modules.ops.infrastructure.sqlite_schema import StorageError
from modules.project.infrastructure.cutover import lock_target, save_cutover
from modules.workflow.infrastructure.cutover import import_requests


def apply(dsn, args, tables, archive, digest):
    with psycopg.connect(dsn) as db:
        # Same database-wide ownership lock as ManagedReportStorage.acquire_runtime_owner.
        if not db.execute("SELECT pg_try_advisory_xact_lock(%s)", (1733795847,)).fetchone()[0]:
            raise ValueError("stop the managed runtime before cutover")
        today = db.execute("SELECT (statement_timestamp() AT TIME ZONE 'UTC')::date").fetchone()[0]
        require_safe_budget_day(tables, today)
        if not lock_target(db, args.project, args.workflow, args.remote, digest):
            return "already_imported"
        import_requests(db, args.project, args.workflow, tables["requests"])
        save_cutover(db, args.project, args.workflow, tables, archive, digest)
    return "imported_stopped"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--project", type=UUID)
    parser.add_argument("--workflow", type=UUID)
    parser.add_argument("--remote")
    parser.add_argument("--apply", metavar="SOURCE_SHA256")
    args = parser.parse_args()
    if args.apply is not None and not (args.project and args.workflow and args.remote):
        parser.error("--apply requires --project, --workflow and --remote")
    try:
        tables, archive, digest = read_snapshot(args.source)
        status = "offline_snapshot"
        if args.apply is not None:
            if args.apply != digest.hex():
                parser.error("source digest mismatch")
            dsn = os.environ.get("SUPERVISOR_POSTGRES_DSN", "").strip()
            if not dsn:
                parser.error("SUPERVISOR_POSTGRES_DSN is required")
            status = apply(dsn, args, tables, archive, digest)
    except StorageError as exc:
        parser.exit(1, f"{exc}\n")
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, psycopg.Error):
        parser.exit(1, "Cutover not confirmed. Check the offline snapshot, target, STOP and receipt before retrying.\n")
    print(json.dumps({"status": status, "sha256": digest.hex(),
                      "rows": {name: len(rows) for name, rows in tables.items()}}))


if __name__ == "__main__":
    main()
