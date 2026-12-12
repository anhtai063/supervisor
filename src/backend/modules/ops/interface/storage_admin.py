"""Supervisor storage administration."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from modules.ops.infrastructure.legacy_migration import import_legacy
from modules.legacy.llm_metrics import metrics
from modules.ops.infrastructure.publication import rename_snapshot, sync_directory
from modules.legacy.storage import (
    DB_NAME, LEGACY_NAMES, VERSION, Storage, StorageError, connect, publish_new, validate_database, validate_schema,
)
from modules.policy.domain.task_manifest import ManifestError

MANIFEST = "manifest.json"
CONFIRMATION = "confirmation.sqlite3"
BACKUP_FORMAT = 2
CONFIRMATION_PROTOCOL = 1
_BACKUP_NAME = re.compile(r"supervisor-\d{8}T\d{6}Z-[0-9a-f]{32}")


def _checksum(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def export_history(data_dir: Path, destination: Path) -> int:
    for name in (*LEGACY_NAMES, DB_NAME, DB_NAME + "-journal", DB_NAME + "-wal", DB_NAME + "-shm"):
        reserved = data_dir / name
        if destination.resolve() == reserved.resolve() or (
            destination.exists() and reserved.exists() and destination.samefile(reserved)
        ):
            raise StorageError("export destination must differ from runtime and legacy files")
    with closing(connect(data_dir / DB_NAME, "ro")) as db:
        validate_schema(db)
        # A single SELECT observes one consistent snapshot and finishes before publishing.
        snapshot = [row[0] for row in db.execute("SELECT history_json FROM rounds ORDER BY id")]
    with tempfile.TemporaryDirectory(prefix=".supervisor-export-", dir=destination.parent) as work:
        staged = Path(work) / "history.jsonl"
        with staged.open("w", encoding="utf-8", newline="\n") as target:
            for record in snapshot:
                target.write(record + "\n")
            target.flush()
            os.fsync(target.fileno())
        staged.replace(destination)
    return len(snapshot)


def _copy_database(source: Path, destination: Path) -> None:
    deadline = time.monotonic() + 30

    def check_deadline(status, remaining, total):
        if remaining and time.monotonic() >= deadline:
            raise StorageError("SQLite backup exceeded its copy deadline")

    with closing(connect(source, "ro")) as src, closing(connect(destination, "rwc")) as dst:
        validate_schema(src)
        src.backup(dst, pages=128, progress=check_deadline, sleep=0.05)
    validate_database(destination)
    with destination.open("rb+") as file:
        os.fsync(file.fileno())


def _read_manifest(snapshot: Path) -> tuple[dict, str]:
    try:
        raw = (snapshot / MANIFEST).read_bytes()
        manifest = json.loads(raw)
        checksum = manifest["sha256"]
        created = datetime.fromisoformat(manifest["created_at"])
        if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError
        if created.utcoffset() != timedelta(0):
            raise ValueError
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        raise StorageError("backup manifest is unreadable or malformed") from None
    if type(manifest.get("schema_version")) is not int or not 2 <= manifest["schema_version"] <= VERSION:
        raise StorageError("backup schema version mismatch")
    if (type(manifest.get("backup_format")) is not int or manifest["backup_format"] != BACKUP_FORMAT
            or not isinstance(manifest.get("snapshot_id"), str)
            or not _BACKUP_NAME.fullmatch(manifest["snapshot_id"])):
        raise StorageError("backup publication is unconfirmed: unsupported manifest format")
    if not manifest["snapshot_id"].startswith("supervisor-" + created.strftime("%Y%m%dT%H%M%SZ") + "-"):
        raise StorageError("backup publication is unconfirmed: inconsistent snapshot timestamp")
    return manifest, hashlib.sha256(raw).hexdigest()


def _confirmation_values(manifest: dict, digest: str) -> tuple:
    return (CONFIRMATION_PROTOCOL, manifest["snapshot_id"], manifest["sha256"],
            digest, manifest["schema_version"])


def _initialize_confirmation(path: Path) -> None:
    with closing(connect(path, "rwc")) as db:
        db.execute("PRAGMA synchronous=EXTRA")
        db.execute(
            "CREATE TABLE receipt (protocol INTEGER PRIMARY KEY, snapshot_id TEXT NOT NULL, "
            "database_checksum TEXT NOT NULL, manifest_digest TEXT NOT NULL, schema_version INTEGER NOT NULL)"
        )
    with path.open("rb+") as file:
        os.fsync(file.fileno())


def _commit_confirmation(snapshot: Path, values: tuple) -> None:
    with closing(connect(snapshot / CONFIRMATION)) as db:
        # The receipt directory entry predates publication. SQLite controls
        # receipt visibility and the DELETE journal commit/sync protocol.
        db.execute("PRAGMA synchronous=EXTRA")
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO receipt VALUES (?, ?, ?, ?, ?)", values)
        db.commit()


def _require_confirmed_snapshot(snapshot: Path) -> dict:
    try:
        names = {entry.name for entry in snapshot.iterdir()}
        if snapshot.is_symlink() or names != {DB_NAME, MANIFEST, CONFIRMATION}:
            raise ValueError
        for name in names:
            path = snapshot / name
            if path.is_symlink() or not path.is_file():
                raise ValueError
        manifest, digest = _read_manifest(snapshot)
        if manifest["snapshot_id"] != snapshot.name:
            raise ValueError
        with closing(connect(snapshot / CONFIRMATION, "ro")) as db:
            rows = [tuple(row) for row in db.execute(
                "SELECT protocol, snapshot_id, database_checksum, manifest_digest, schema_version FROM receipt"
            )]
            if rows != [_confirmation_values(manifest, digest)]:
                raise ValueError
    except (ValueError, OSError, sqlite3.Error):
        raise StorageError("backup publication is unconfirmed: positive receipt required") from None
    return manifest


def _backup_root(path: Path) -> None:
    missing = []
    current = path.absolute()
    while not current.exists():
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        directory.mkdir(exist_ok=True)
        sync_directory(directory.parent)


def _publish_backup(staged: Path, destination: Path) -> None:
    sync_directory(staged)
    try:
        rename_snapshot(staged, destination)
        sync_directory(staged.parent)
        sync_directory(destination.parent)
        sync_directory(destination)
    except OSError:
        if not staged.exists():
            raise StorageError("backup_publication_uncertain: retain snapshot for reconciliation") from None
        raise

def _backup_clock() -> datetime:
    return datetime.now(timezone.utc)


def backup(data_dir: Path, backup_root: Path) -> Path:
    now = _backup_clock()
    _backup_root(backup_root)
    name = "supervisor-" + now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex
    destination = backup_root / name
    with tempfile.TemporaryDirectory(prefix=".supervisor-backup-", dir=backup_root) as work:
        staged = Path(work) / "snapshot"
        staged.mkdir()
        database = staged / DB_NAME
        _copy_database(data_dir / DB_NAME, database)
        with (staged / MANIFEST).open("w", encoding="utf-8") as manifest:
            json.dump({"sha256": _checksum(database), "schema_version": VERSION,
                       "backup_format": BACKUP_FORMAT, "snapshot_id": name,
                       "created_at": now.isoformat()}, manifest)
            manifest.flush()
            os.fsync(manifest.fileno())
        manifest, digest = _read_manifest(staged)
        _initialize_confirmation(staged / CONFIRMATION)
        _publish_backup(staged, destination)
        try:
            _commit_confirmation(destination, _confirmation_values(manifest, digest))
            _require_confirmed_snapshot(destination)
        except (StorageError, OSError, sqlite3.Error):
            raise StorageError("backup_confirmation_uncertain: reconcile the snapshot before use") from None
    return destination


def restore(snapshot: Path, data_dir: Path) -> None:
    manifest = _require_confirmed_snapshot(snapshot)
    source = snapshot / DB_NAME
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".supervisor-restore-", dir=data_dir) as work:
        staged = Path(work) / DB_NAME
        # Verify the exact bytes that will be published.
        with source.open("rb") as original, staged.open("xb") as copy:
            shutil.copyfileobj(original, copy)
            copy.flush()
            os.fsync(copy.fileno())
        if manifest.get("sha256") != _checksum(staged):
            raise StorageError("backup checksum mismatch")
        validate_database(staged, version=manifest["schema_version"])
        publish_new(staged, data_dir / DB_NAME)


def prune(backup_root: Path, *, now: datetime | None = None) -> int:
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=30)
    removed = 0
    retained_valid = False
    for folder in sorted(backup_root.iterdir(), reverse=True):
        if not _BACKUP_NAME.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        try:
            created = datetime.strptime(folder.name[11:27], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        try:
            manifest = _require_confirmed_snapshot(folder)
            if manifest["sha256"] != _checksum(folder / DB_NAME):
                continue
            validate_database(folder / DB_NAME, version=manifest["schema_version"])
            if not retained_valid:
                retained_valid = True
                continue
        except (StorageError, OSError, sqlite3.Error):
            continue
        if created >= cutoff:
            continue
        quarantined = backup_root / (".supervisor-pruned-" + uuid4().hex)
        try:
            rename_snapshot(folder, quarantined)
        except FileNotFoundError:
            continue
        for name in (DB_NAME, MANIFEST, CONFIRMATION):
            (quarantined / name).unlink()
        quarantined.rmdir()
        removed += 1
    return removed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    migration = sub.add_parser("migrate")
    migration.add_argument("data_dir", type=Path)
    migration.add_argument("--legacy-cutoff", help="verified exclusive legacy intake cutoff with UTC offset")
    migration.add_argument("--apply", action="store_true")
    approval = sub.add_parser("approve-manifest", help="register the approved manifest for the configured workflow")
    approval.add_argument("data_dir", type=Path)
    approval.add_argument("manifest", type=Path)
    for command, argument in (("export", "destination"), ("backup", "backup_root"),
                              ("restore", "snapshot")):
        command_parser = sub.add_parser(command)
        command_parser.add_argument("data_dir", type=Path)
        command_parser.add_argument(argument, type=Path)
    sub.add_parser("prune").add_argument("backup_root", type=Path)
    sub.add_parser("llm-metrics").add_argument("data_dir", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "migrate":
            result = import_legacy(args.data_dir, dry_run=not args.apply, legacy_cutoff=args.legacy_cutoff)
        elif args.command == "approve-manifest":
            manifest = Storage(args.data_dir).approve_manifest(1, args.manifest.read_text(encoding="utf-8"))
            result = {"revision": manifest.revision, "digest": manifest.digest}
        elif args.command == "export":
            result = {"rounds": export_history(args.data_dir, args.destination)}
        elif args.command == "backup":
            result = {"snapshot": str(backup(args.data_dir, args.backup_root))}
        elif args.command == "restore":
            restore(args.snapshot, args.data_dir)
            result = {"status": "restored"}
        elif args.command == "llm-metrics":
            result = metrics(args.data_dir)
        else:
            result = {"removed": prune(args.backup_root)}
    except (StorageError, ManifestError) as exc:
        parser.exit(1, f"{exc}\n")
    except (OSError, sqlite3.Error, UnicodeError):
        parser.exit(1, "storage operation failed; check paths, permissions and database availability\n")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
