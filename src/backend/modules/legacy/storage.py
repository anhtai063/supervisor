"""SQLite round and request persistence for the configured workflow."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import time
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from modules.legacy.history import safe_history, signature as safe_signature
from modules.policy.domain.decision_context import DecisionContext
from modules.policy.domain.task_manifest import ManifestError, TaskEvidence, TaskManifest, WorkflowTask, parse_manifest

DB_NAME = "supervisor.sqlite3"
LEGACY_NAMES = ("state.json", "history.jsonl")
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
_LLM_OUTCOME_CATEGORIES = {
    "timeout", "http_error", "network_error", "local_io", "forbidden_command", "credential_access",
    "system_or_scope", "path_or_env", "test_tampering", "verdict_not_allowed", "irrelevant_or_empty",
    "delegation_rejected",
}
_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
for _version, _added in enumerate((
    {"requests"}, {"request_queue"}, {"notification_outbox"}, {"task_manifests", "manifest_tasks"},
    {"coverage_evidence"}, {"llm_attempts"}, {"decision_queue"},
    set(),
), start=3):
    _TABLES[_version] = _TABLES[_version - 1] | _added


class StorageError(RuntimeError):
    """Stable operator-facing errors without SQL parameters or untrusted input."""


class RequestConflict(StorageError):
    """The request ID is already bound to a different fingerprint."""


class _AuthorityChanged(StorageError):
    """The named SQLite artifacts changed during startup validation."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def utc_day() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _epoch_ms() -> int:
    return time.time_ns() // 1_000_000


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


def validate_database(path: Path, *, version: int = VERSION) -> None:
    with closing(connect(path, "ro")) as db:
        validate_contents(db, version=version)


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


def _has_legacy_files(root: Path) -> bool:
    return any((root / name).exists() or (root / name).is_symlink() for name in LEGACY_NAMES)


def _file_identity(path: Path) -> tuple | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise StorageError("unsupported SQLite authority artifact")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink


def _authority_artifacts(path: Path) -> tuple:
    database = _file_identity(path)
    journal = _file_identity(path.with_name(path.name + "-journal"))
    for suffix in ("-wal", "-shm"):
        if _file_identity(path.with_name(path.name + suffix)) is not None:
            raise StorageError("unsupported SQLite authority sidecar")
    if database is None and journal is not None:
        raise StorageError("incomplete SQLite authority artifacts")
    return database, journal


def _fingerprint(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _validate_authority(db: sqlite3.Connection, root: Path) -> int:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    validate_contents(db, version=version)
    if _has_legacy_files(root) and not db.execute("SELECT 1 FROM legacy_imports").fetchone():
        raise StorageError("legacy files require explicit migration")
    return version


def _recover_authority(path: Path, artifacts: tuple) -> int:
    journal = path.with_name(path.name + "-journal")

    def check() -> None:
        if (_authority_artifacts(path) != artifacts or
                (_fingerprint(path), _fingerprint(journal)) != fingerprints or
                _authority_artifacts(path) != artifacts):
            raise StorageError("SQLite authority changed during recovery preflight")

    fingerprints = _fingerprint(path), _fingerprint(journal)
    with journal.open("rb") as source:
        # Supervisor never uses ATTACH. Refuse journals with a possible
        # super-journal pointer before SQLite can follow it on the clone.
        source.seek(-8, os.SEEK_END)
        if source.read(8) == bytes.fromhex("d9d505f920a163d7"):
            raise StorageError("unsupported SQLite super-journal")
    with TemporaryDirectory(prefix="supervisor-authority-check-") as work:
        clone = Path(work) / path.name
        clone_journal = clone.with_name(journal.name)
        shutil.copyfile(path, clone)
        shutil.copyfile(journal, clone_journal)
        if (_fingerprint(clone), _fingerprint(clone_journal)) != fingerprints:
            raise StorageError("SQLite authority changed while staging recovery")
        check()
        with closing(connect(clone)) as db:
            _validate_authority(db, path.parent)
    check()
    # Opening SQLite binds the database handle. Recheck the named pair before
    # any SQLite statement can initiate recovery. DATA_DIR is owner-only.
    with closing(_open_sqlite(path, "rw")) as db:
        check()
        _configure(db)
        return _validate_authority(db, path.parent)


def _preflight_authority(path: Path, artifacts: tuple) -> int:
    with ExitStack() as reader:
        try:
            db = reader.enter_context(closing(connect(path, "ro")))
            db.execute("BEGIN")
            version = _validate_authority(db, path.parent)
        except sqlite3.Error as exc:
            if artifacts[1] is None or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY_ROLLBACK:
                raise
            # Recovery needs SQLite's EXCLUSIVE lock. Close the probe first.
            reader.close()
            return _recover_authority(path, artifacts)
        else:
            # Keep the validated read snapshot locked while testing whether
            # SQLite can obtain RESERVED. Journal existence alone cannot
            # distinguish a crashed transaction from a live writer.
            _check_idle_authority(path, artifacts)
            return version


def _check_idle_authority(path: Path, artifacts: tuple) -> None:
    def check_identity() -> None:
        if _authority_artifacts(path) != artifacts:
            raise _AuthorityChanged("SQLite authority artifacts changed during preflight")

    check_identity()
    with closing(_open_sqlite(path, "rw")) as db:
        check_identity()
        _configure(db)
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 0xff) == sqlite3.SQLITE_BUSY:
                raise StorageError("SQLite authority writer is active") from None
            raise
        # A lock probe performs no data writes or journal removal.
        check_identity()
        db.rollback()


def _preflight_published_authority(path: Path, artifacts: tuple) -> int:
    try:
        return _preflight_authority(path, artifacts)
    except _AuthorityChanged:
        current = _authority_artifacts(path)
        before, after = artifacts[0], current[0]
        # POSIX publication briefly leaves both the staged and published
        # names linked to one inode. Revalidate from scratch after staging
        # cleanup changes ctime and nlink, without accepting a replacement.
        if (before is None or after is None or before[:4] != after[:4] or
                (before[-1], after[-1]) != (2, 1) or artifacts[1] is not None or current[1] is not None):
            raise
        return _preflight_authority(path, current)


def _initialize_new(root: Path, authority: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".supervisor-init-", dir=root) as work:
        staged = Path(work) / DB_NAME
        with closing(connect(staged, "rwc")) as db:
            db.execute("BEGIN IMMEDIATE")
            initialize(db)
            db.commit()
            validate_contents(db)
        if _has_legacy_files(root):
            raise StorageError("legacy files require explicit migration")
        try:
            publish_new(staged, authority)
        except FileExistsError:
            # Startup subsequently validates the winning authority.
            pass


@dataclass(frozen=True)
class RoundContext:
    session: int
    round_no: int
    prev_signature: str | None
    prev_same_count: int
    revision: int


@dataclass(frozen=True)
class RequestRecord:
    request_id: str
    state: str
    response_json: str | None


@dataclass(frozen=True)
class ExecutionClaim:
    request_id: str
    owner: str
    fence: int
    commit_oid: str
    self_blocked: bool


class Storage:
    def __init__(self, data_dir: str | Path):
        root = Path(data_dir)
        self.path = root / DB_NAME
        try:
            artifacts = _authority_artifacts(self.path)
            if artifacts[0] is None:
                if _has_legacy_files(root):
                    raise StorageError("legacy files require explicit migration")
                _initialize_new(root, self.path)
                artifacts = _authority_artifacts(self.path)
            if _preflight_published_authority(self.path, artifacts) < VERSION:
                with closing(connect(self.path)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    previous = _validate_authority(db, root)
                    if previous < VERSION:
                        _apply_migrations(db, previous)
                        validate_contents(db)
                        db.commit()
        except (OSError, sqlite3.Error):
            raise StorageError("cannot open Supervisor storage") from None

    @contextmanager
    def _read(self):
        try:
            with closing(connect(self.path, "ro")) as db:
                yield db
        except sqlite3.Error:
            raise StorageError("cannot read Supervisor storage") from None

    @staticmethod
    def _context(db: sqlite3.Connection) -> RoundContext:
        row = db.execute(
            "SELECT * FROM sessions WHERE workflow_id=1 ORDER BY session_no DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return RoundContext(1, 1, None, 0, 0)
        if not row["is_open"]:
            return RoundContext(row["session_no"] + 1, 1, None, 0, row["revision"])
        return RoundContext(row["session_no"], row["last_round"] + 1,
                            row["last_signature"], row["same_count"], row["revision"])

    def next_round(self) -> RoundContext:
        with self._read() as db:
            return self._context(db)

    def recent(self, limit: int = 5) -> list[dict]:
        with self._read() as db:
            rows = list(db.execute(
                "SELECT history_json FROM rounds WHERE workflow_id=1 ORDER BY id DESC LIMIT ?",
                (limit,),
            ))
        return [json.loads(row[0]) for row in reversed(rows)]

    def approve_manifest(self, workflow_id: int, markdown: str) -> TaskManifest:
        """Register an operator-approved manifest. A report cannot call this API."""
        manifest = parse_manifest(markdown)
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute(
                    "SELECT revision, digest FROM task_manifests WHERE workflow_id=? ORDER BY revision DESC LIMIT 1",
                    (workflow_id,),
                ).fetchone()
                if previous is not None:
                    if previous["revision"] == manifest.revision and previous["digest"] == manifest.digest:
                        return manifest
                    if previous["revision"] >= manifest.revision:
                        raise ManifestError("manifest revision must advance")
                    for task in manifest.tasks:
                        prior = db.execute(
                            "SELECT revision, criteria, manifest_revision FROM manifest_tasks "
                            "WHERE workflow_id=? AND task_id=? ORDER BY manifest_revision DESC LIMIT 1",
                            (workflow_id, task.task_id),
                        ).fetchone()
                        if prior is not None and (
                            task.revision < prior["revision"] or
                            (task.revision == prior["revision"] and
                             (task.criteria != prior["criteria"] or prior["manifest_revision"] != previous["revision"]))
                        ):
                            raise ManifestError("changed or reopened task requires an advanced task revision")
                db.execute("INSERT INTO task_manifests VALUES (?, ?, ?, ?, ?)",
                           (workflow_id, manifest.revision, manifest.baseline, manifest.digest, utc_now()))
                db.executemany("INSERT INTO manifest_tasks VALUES (?, ?, ?, ?, ?, ?)", [
                    (workflow_id, manifest.revision, task.task_id, task.revision, task.required, task.criteria)
                    for task in manifest.tasks
                ])
                db.commit()
        except sqlite3.Error:
            raise StorageError("manifest approval was not confirmed") from None
        return manifest

    def approved_manifest(self, workflow_id: int) -> TaskManifest | None:
        with self._read() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT revision, baseline_oid, digest FROM task_manifests WHERE workflow_id=? "
                "ORDER BY revision DESC LIMIT 1", (workflow_id,),
            ).fetchone()
            if row is None:
                return None
            tasks = tuple(WorkflowTask(task[0], task[1], bool(task[2]), task[3]) for task in db.execute(
                "SELECT task_id, revision, required, criteria FROM manifest_tasks "
                "WHERE workflow_id=? AND manifest_revision=? ORDER BY task_id",
                (workflow_id, row["revision"]),
            ))
            manifest = TaskManifest(row["revision"], row["baseline_oid"], tasks)
            if manifest.digest != row["digest"]:
                raise StorageError("approved manifest digest mismatch")
            return manifest

    def evidence_commits(self, workflow_id: int, revision: int, profile: str) -> list[tuple[str, int, str]]:
        with self._read() as db:
            return [tuple(row) for row in db.execute(
                "SELECT task_id, task_revision, commit_oid FROM coverage_evidence "
                "WHERE workflow_id=? AND manifest_revision=? AND verification_profile=?",
                (workflow_id, revision, profile),
            )]

    def register_request(self, request_id: str, fingerprint: str, *,
                         executable: tuple[str, bool] | None = None) -> RequestRecord:
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise StorageError("invalid request ID")
        if not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
            raise StorageError("invalid request fingerprint")
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                now = utc_now()
                db.execute(
                    "INSERT INTO requests(workflow_id, request_id, fingerprint, state, created_at, updated_at) "
                    "VALUES (1, ?, ?, 'registered', ?, ?) ON CONFLICT(workflow_id, request_id) DO NOTHING",
                    (request_id, fingerprint, now, now),
                )
                row = db.execute(
                    "SELECT fingerprint, state, response_json FROM requests WHERE workflow_id=1 AND request_id=?",
                    (request_id,),
                ).fetchone()
                # Finalized rows retain both the replay result and the ID
                # reservation for the lifetime of the workflow.
                if row["fingerprint"] != fingerprint:
                    raise RequestConflict("request ID already has a different payload")
                if executable is not None and row["state"] == "registered":
                    db.execute(
                        "INSERT INTO request_queue(workflow_id, request_id, commit_oid, self_blocked) "
                        "VALUES (1, ?, ?, ?) ON CONFLICT(workflow_id, request_id) DO NOTHING",
                        (request_id, *executable),
                    )
                db.commit()
                return RequestRecord(request_id, row["state"], row["response_json"])
        except sqlite3.Error:
            raise StorageError("request registration was not confirmed") from None

    def request_status(self, workflow_id: int, request_id: str) -> dict:
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise StorageError("invalid request ID")
        with self._read() as db:
            row = db.execute(
                "SELECT q.state, q.session_no, q.round_no, q.response_json, r.history_json "
                "FROM requests AS q LEFT JOIN rounds AS r USING(workflow_id, session_no, round_no) "
                "WHERE q.workflow_id=? AND q.request_id=?", (workflow_id, request_id),
            ).fetchone()
        if row is None:
            return {"status": "unknown_request"}
        if row["state"] != "finalized":
            return {"status": row["state"]}
        history = json.loads(row["history_json"])
        return {
            "status": "finalized",
            "session": row["session_no"],
            "round": row["round_no"],
            "canonical_sha": history["verifier"].get("resolved_commit"),
            "result": json.loads(row["response_json"]),
        }

    def transition_request(self, request_id: str, expected: str, state: str) -> bool:
        try:
            with closing(connect(self.path)) as db:
                cursor = db.execute(
                    "UPDATE requests SET state=?, updated_at=? WHERE workflow_id=1 AND request_id=? AND state=? "
                    "AND NOT EXISTS (SELECT 1 FROM request_queue q WHERE q.workflow_id=requests.workflow_id "
                    "AND q.request_id=requests.request_id)",
                    (state, utc_now(), request_id, expected),
                )
                return cursor.rowcount == 1
        except sqlite3.Error:
            raise StorageError("request transition was not confirmed") from None

    def claim_request(self, request_id: str, owner: str) -> ExecutionClaim | None:
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "UPDATE request_queue SET owner=?, fence=fence+1 WHERE workflow_id=1 AND request_id=? "
                    "AND EXISTS (SELECT 1 FROM requests r WHERE r.workflow_id=1 AND r.request_id=? "
                    "AND r.state='registered') AND NOT EXISTS "
                    "(SELECT 1 FROM request_queue active WHERE active.workflow_id=1 AND owner IS NOT NULL) "
                    "RETURNING fence, commit_oid, self_blocked",
                    (owner, request_id, request_id),
                ).fetchone()
                if row is None:
                    return None
                db.execute(
                    "UPDATE requests SET state='running', updated_at=? WHERE workflow_id=1 AND request_id=?",
                    (utc_now(), request_id),
                )
                db.commit()
                return ExecutionClaim(request_id, owner, row["fence"], row["commit_oid"], bool(row["self_blocked"]))
        except sqlite3.Error:
            raise StorageError("request claim was not confirmed") from None

    @staticmethod
    def _release_claim(db: sqlite3.Connection, claim: ExecutionClaim) -> bool:
        cursor = db.execute(
            "UPDATE request_queue SET owner=NULL, fence=fence+1 "
            "WHERE workflow_id=1 AND request_id=? AND owner=? AND fence=?",
            (claim.request_id, claim.owner, claim.fence),
        )
        return cursor.rowcount == 1

    def reconcile_claim(self, claim: ExecutionClaim) -> bool:
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                if not self._release_claim(db, claim):
                    return False
                db.execute(
                    "UPDATE requests SET state='reconcile', updated_at=? WHERE workflow_id=1 AND request_id=?",
                    (utc_now(), claim.request_id),
                )
                db.commit()
                return True
        except sqlite3.Error:
            raise StorageError("request reconciliation was not confirmed") from None

    def reconcile_startup(self) -> None:
        """Run only while holding the exclusive service runtime lock."""
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE request_queue SET owner=NULL, fence=fence+1 WHERE owner IS NOT NULL")
                db.execute(
                    "UPDATE requests SET state='reconcile', updated_at=? WHERE state='running'", (utc_now(),),
                )
                db.execute(
                    "UPDATE notification_outbox SET state='ambiguous', updated_at=? WHERE state='sending'",
                    (utc_now(),),
                )
                db.execute(
                    "UPDATE llm_budget_days SET calls=calls-(SELECT count(*) FROM llm_attempts a "
                    "WHERE a.day=llm_budget_days.day AND a.outcome='reserved')",
                )
                db.execute(
                    "UPDATE llm_attempts SET outcome=CASE outcome WHEN 'reserved' THEN 'not_sent' ELSE 'unknown' END, "
                    "finished_at=? WHERE outcome IN ('reserved', 'dispatching')", (utc_now(),),
                )
                db.execute(
                    "UPDATE decision_queue SET state=CASE WHEN expires_ms<=? THEN 'expired' ELSE 'ambiguous' END "
                    "WHERE state='pending'", (_epoch_ms(),),
                )
                db.commit()
        except sqlite3.Error:
            raise StorageError("startup request reconciliation was not confirmed") from None

    def enqueue_decision(self, workflow_id: int, key: str, provider: str, timeout_ms: int,
                         *, request_id: str | None = None, context: DecisionContext | None = None) -> str:
        if not _REQUEST_ID.fullmatch(key) or type(timeout_ms) is not int or not 1 <= timeout_ms <= 300_000:
            raise StorageError("invalid decision reservation")
        decision_id = uuid4().hex
        scope = context.scope_id if context else None
        context_json = context.encoded() if context else None
        digest = context.digest() if context else None
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                now = _epoch_ms()
                db.execute(
                    "INSERT INTO decision_queue(decision_id, workflow_id, request_id, idempotency_key, provider, "
                    "state, created_ms, expires_ms, scope_id, context_json, context_digest) "
                    "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?) "
                    "ON CONFLICT(workflow_id, idempotency_key) DO NOTHING",
                    (decision_id, workflow_id, request_id, key, provider, now, now + timeout_ms,
                     scope, context_json, digest),
                )
                row = db.execute(
                    "SELECT decision_id, provider, request_id, context_digest FROM decision_queue "
                    "WHERE workflow_id=? AND idempotency_key=?", (workflow_id, key),
                ).fetchone()
                if (row["provider"], row["request_id"], row["context_digest"]) != (provider, request_id, digest):
                    raise StorageError("decision idempotency conflict")
                db.commit()
                return row["decision_id"]
        except sqlite3.Error:
            raise StorageError("decision reservation was not confirmed") from None

    def decision_status(self, workflow_id: int, decision_id: str) -> dict | None:
        with self._read() as db:
            row = db.execute(
                "SELECT decision_id, provider, state, expires_ms, action FROM decision_queue "
                "WHERE workflow_id=? AND decision_id=?", (workflow_id, decision_id),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        if result["state"] == "pending" and result["expires_ms"] <= _epoch_ms():
            result["state"] = "expired"
        return result

    def pending_decisions(self, workflow_id: int, scope: str) -> list[dict]:
        with self._read() as db:
            return [dict(row) for row in db.execute(
                "SELECT decision_id, request_id, expires_ms, context_digest, context_json FROM decision_queue "
                "WHERE workflow_id=? AND scope_id=? AND provider='external_mcp' AND state='pending' AND expires_ms>? "
                "ORDER BY created_ms LIMIT 50", (workflow_id, scope, _epoch_ms()),
            )]

    def expire_decision(self, workflow_id: int, decision_id: str) -> None:
        try:
            with closing(connect(self.path)) as db:
                db.execute(
                    "UPDATE decision_queue SET state='expired' WHERE workflow_id=? AND decision_id=? AND state='pending'",
                    (workflow_id, decision_id),
                )
        except sqlite3.Error:
            raise StorageError("decision expiration was not confirmed") from None

    def submit_decision(self, workflow_id: int, decision_id: str, provider: str,
                        submission_id: str, action: str, *, scope: str | None = None,
                        context_digest: str | None = None) -> None:
        if not _REQUEST_ID.fullmatch(submission_id):
            raise StorageError("invalid decision submission ID")
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT state, expires_ms, submission_id, action FROM decision_queue "
                    "WHERE workflow_id=? AND decision_id=? AND provider=? AND scope_id IS ? AND context_digest IS ?",
                    (workflow_id, decision_id, provider, scope, context_digest),
                ).fetchone()
                if row is None:
                    raise StorageError("unknown decision correlation")
                if row["state"] == "decided":
                    if (row["submission_id"], row["action"]) == (submission_id, action):
                        return
                    raise StorageError("decision already settled")
                if row["state"] != "pending" or row["expires_ms"] <= _epoch_ms():
                    raise StorageError("decision is no longer pending")
                db.execute(
                    "UPDATE decision_queue SET state='decided', submission_id=?, action=? WHERE decision_id=?",
                    (submission_id, action, decision_id),
                )
                db.commit()
        except sqlite3.Error:
            raise StorageError("decision submission was not confirmed") from None

    def pending_notifications(self, destination_digest: str) -> list[str]:
        with self._read() as db:
            return [row[0] for row in db.execute(
                "SELECT delivery_id FROM notification_outbox WHERE destination_digest=? AND state='pending' "
                "ORDER BY rowid", (destination_digest,),
            )]

    def claim_notification(self, delivery_id: str, destination_digest: str) -> dict[str, str] | None:
        try:
            with closing(connect(self.path)) as db:
                # The claim is committed before external I/O. A crash after
                # this point is ambiguous, even if no byte reached the receiver.
                with closing(db.execute(
                    "UPDATE notification_outbox SET state='sending', updated_at=? "
                    "WHERE delivery_id=? AND destination_digest=? AND state='pending' RETURNING payload_json",
                    (utc_now(), delivery_id, destination_digest),
                )) as cursor:
                    row = cursor.fetchone()
                return json.loads(row[0]) if row is not None else None
        except sqlite3.Error:
            raise StorageError("notification claim was not confirmed") from None

    def finish_notification(self, delivery_id: str, delivered: bool) -> None:
        try:
            with closing(connect(self.path)) as db:
                db.execute(
                    "UPDATE notification_outbox SET state=?, updated_at=? WHERE delivery_id=? AND state='sending'",
                    ("delivered" if delivered else "ambiguous", utc_now(), delivery_id),
                )
        except sqlite3.Error:
            raise StorageError("notification outcome was not confirmed") from None

    @staticmethod
    def _commit(db: sqlite3.Connection) -> None:
        db.commit()

    @staticmethod
    def _write_session(db, ctx, signature, same_count, keep_open):
        db.execute(
            """INSERT INTO sessions VALUES (1, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(workflow_id, session_no) DO UPDATE SET
               last_round=excluded.last_round, last_signature=excluded.last_signature,
               same_count=excluded.same_count, is_open=excluded.is_open, revision=excluded.revision""",
            (ctx.session, ctx.round_no, signature, same_count, keep_open, ctx.revision + 1),
        )

    def finalize(self, ctx: RoundContext, signature: str | None, same_count: int,
                 record: dict, *, request_id: str | None = None,
                 response: dict[str, str] | None = None, claim: ExecutionClaim | None = None,
                 notification: tuple[str, dict[str, str]] | None = None,
                 evidence: TaskEvidence | None = None, coverage_scope: tuple[int, str] | None = None,
                 round_token: str | None = None) -> str:
        write_id = uuid4().hex
        record = safe_history(record)
        if (record["session"], record["round"]) != (ctx.session, ctx.round_no):
            raise StorageError("history/context mismatch")
        verdict = record["verdict"]
        if request_id is not None and (response is None or response.get("verdict") != verdict):
            raise StorageError("request response does not match round verdict")
        if evidence is not None:
            result = record["verifier"]
            if (claim is None or result["status"] != "pass" or result.get("phase") != "test" or
                    result.get("exit_code") != 0 or result.get("timed_out") or
                    record["commit"] != evidence.commit_oid or result.get("resolved_commit") != evidence.commit_oid):
                raise StorageError("coverage evidence requires matching v2 verifier PASS")
        payload = json.dumps(record, separators=(",", ":"), allow_nan=False)
        committing = False
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                if self._context(db) != ctx:
                    raise StorageError("stale Supervisor round context")
                if claim is not None:
                    if claim.request_id != request_id or not self._release_claim(db, claim):
                        raise StorageError("stale request owner")
                elif request_id is not None and db.execute(
                    "SELECT 1 FROM request_queue WHERE workflow_id=1 AND request_id=?", (request_id,),
                ).fetchone():
                    raise StorageError("request requires a worker claim")
                db.execute(
                    "INSERT INTO rounds(workflow_id, session_no, round_no, write_id, verdict, "
                    "history_json, origin) VALUES (1, ?, ?, ?, ?, ?, 'live')",
                    (ctx.session, ctx.round_no, write_id, verdict, payload),
                )
                if request_id is not None:
                    cursor = db.execute(
                        "UPDATE requests SET state='finalized', session_no=?, round_no=?, response_json=?, "
                        "updated_at=? WHERE workflow_id=1 AND request_id=? AND state='running'",
                        (ctx.session, ctx.round_no, json.dumps(response, ensure_ascii=False), utc_now(), request_id),
                    )
                    if cursor.rowcount != 1:
                        raise StorageError("request is not running")
                self._write_session(db, ctx, safe_signature(signature), same_count, verdict == "continue")
                if round_token is not None:
                    db.execute("UPDATE llm_attempts SET round_write_id=? WHERE workflow_id=1 AND round_token=?",
                               (write_id, round_token))
                expected_manifest = (
                    (evidence.manifest_revision, evidence.manifest_digest) if evidence is not None else coverage_scope
                )
                if expected_manifest is not None:
                    active = db.execute(
                        "SELECT revision, digest FROM task_manifests WHERE workflow_id=1 ORDER BY revision DESC LIMIT 1",
                    ).fetchone()
                    if active is None or tuple(active) != expected_manifest:
                        raise StorageError("approved manifest changed during verification")
                if evidence is not None:
                    db.execute(
                        "INSERT INTO coverage_evidence VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(workflow_id, manifest_revision, task_id, task_revision, commit_oid, "
                        "verification_profile) DO NOTHING",
                        (evidence.manifest_revision, evidence.task_id, evidence.task_revision, evidence.commit_oid,
                         evidence.profile, ctx.session, ctx.round_no, utc_now()),
                    )
                if notification is not None:
                    destination_digest, notice = notification
                    db.execute(
                        "INSERT INTO notification_outbox VALUES (?, ?, ?, 'pending', ?)",
                        (write_id, destination_digest, json.dumps(notice, ensure_ascii=False), utc_now()),
                    )
                committing = True
                self._commit(db)
        except sqlite3.Error:
            # Closing first rolls back any uncommitted write. Only this call's
            # marker can prove that an ambiguous commit reached durable storage.
            if committing and self._has_write(write_id, ctx, verdict, payload):
                return write_id
            raise StorageError("Supervisor round was not confirmed durable") from None
        return write_id

    def _has_write(self, write_id, ctx, verdict, payload) -> bool:
        with self._read() as db:
            return db.execute(
                """SELECT 1 FROM rounds AS r JOIN sessions AS s USING(workflow_id, session_no)
                   WHERE r.write_id=? AND r.workflow_id=1 AND r.session_no=? AND r.round_no=?
                   AND r.verdict=? AND r.history_json=? AND s.last_round>=? AND s.revision>=?""",
                (write_id, ctx.session, ctx.round_no, verdict, payload, ctx.round_no, ctx.revision + 1),
            ).fetchone() is not None

    def reserve_strong_call(self, limit: int) -> bool:
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                reserved = self._reserve_quota(db, utc_day(), limit)
                if reserved:
                    self._commit(db)
                return reserved
        except sqlite3.Error:
            raise StorageError("Supervisor budget reservation was not confirmed") from None

    @staticmethod
    def _reserve_quota(db, day, limit) -> bool:
        if limit <= 0 or db.execute(
            "SELECT 1 FROM legacy_imports WHERE first_safe_utc_day IS NULL OR first_safe_utc_day > ?", (day,),
        ).fetchone():
            return False
        row = db.execute("SELECT calls FROM llm_budget_days WHERE day=?", (day,)).fetchone()
        if row is not None and row[0] >= limit:
            return False
        db.execute("INSERT INTO llm_budget_days VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET calls=calls+1", (day,))
        return True

    def reserve_llm_attempt(self, limit: int, round_token: str, request_id: str | None, attempt_no: int,
                            retry_parent: str | None, model_alias: str, prompt_version: str,
                            filter_version: str) -> str | None:
        attempt_id = uuid4().hex
        try:
            with closing(connect(self.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                day = utc_day()
                if not self._reserve_quota(db, day, limit):
                    return None
                db.execute(
                    "INSERT INTO llm_attempts(attempt_id, workflow_id, request_id, round_token, attempt_no, "
                    "retry_parent, day, outcome, model_alias, prompt_version, filter_version, created_at) "
                    "VALUES (?, 1, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?, ?)",
                    (attempt_id, request_id, round_token, attempt_no, retry_parent, day,
                     model_alias, prompt_version, filter_version, utc_now()),
                )
                self._commit(db)
                return attempt_id
        except sqlite3.Error:
            raise StorageError("LLM attempt reservation was not confirmed") from None

    def dispatch_llm_attempt(self, attempt_id: str) -> None:
        try:
            with closing(connect(self.path)) as db:
                cursor = db.execute(
                    "UPDATE llm_attempts SET outcome='dispatching', dispatched_at=? "
                    "WHERE attempt_id=? AND outcome='reserved'", (utc_now(), attempt_id),
                )
                if cursor.rowcount != 1:
                    raise StorageError("LLM attempt has no dispatch reservation")
        except sqlite3.Error:
            raise StorageError("LLM dispatch was not confirmed") from None

    def finish_llm_attempt(self, attempt_id: str, outcome: str, latency_ms: int,
                           usage: dict[str, int], category: str | None = None) -> None:
        tokens = [usage.get(field) for field in ("prompt_tokens", "completion_tokens")]
        tokens = [value if type(value) is int and 0 <= value <= 2**63-1 else None for value in tokens]
        try:
            with closing(connect(self.path)) as db:
                db.execute(
                    "UPDATE llm_attempts SET outcome=?, finished_at=?, latency_ms=?, prompt_tokens=?, "
                    "completion_tokens=?, category=? WHERE attempt_id=? AND outcome='dispatching'",
                    (outcome, utc_now(), latency_ms, *tokens,
                     category if category in _LLM_OUTCOME_CATEGORIES else None, attempt_id),
                )
        except sqlite3.Error:
            raise StorageError("LLM attempt outcome was not confirmed") from None
