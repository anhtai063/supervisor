"""Local daemon storage. Each operation owns a short SQLite transaction."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from ..domain.lease import Lease, LeaseConflict


class SqliteStore:
    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in (
                    "CREATE TABLE policy(project TEXT NOT NULL, workflow TEXT NOT NULL, stopped INTEGER NOT NULL, generation INTEGER NOT NULL, PRIMARY KEY(project,workflow))",
                    """CREATE TABLE jobs(project TEXT NOT NULL, workflow TEXT NOT NULL,
                       job TEXT NOT NULL, digest TEXT NOT NULL, owner TEXT NOT NULL, fence INTEGER NOT NULL,
                       generation INTEGER NOT NULL, expires REAL NOT NULL, event TEXT,
                       PRIMARY KEY(project,workflow,job), FOREIGN KEY(project,workflow) REFERENCES policy(project,workflow))""",
                    """CREATE TABLE outbox(event TEXT PRIMARY KEY, envelope TEXT NOT NULL,
                       acknowledged INTEGER NOT NULL DEFAULT 0)""",
                ):
                    db.execute(statement)
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise ValueError("unsupported Mediate database version")

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=5000")
            yield db
            db.commit()
        finally:
            db.close()

    @contextmanager
    def _transaction(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def set_stopped(self, project_id, workflow_id, stopped):
        if not isinstance(stopped, bool):
            raise ValueError("expected boolean STOP state")
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO policy VALUES (?,?,0,0)", (project_id, workflow_id))
            db.execute("UPDATE policy SET stopped=?, generation=generation+1 WHERE project=? AND workflow=? AND stopped<>?",
                       (stopped, project_id, workflow_id, stopped))
            return db.execute("SELECT generation FROM policy WHERE project=? AND workflow=?", (project_id, workflow_id)).fetchone()[0]

    def _deadline(self, ttl):
        if type(ttl) is not int or ttl <= 0:
            raise ValueError("expected positive integer TTL")
        return self.clock() + ttl

    def claim(self, project_id, workflow_id, job_id, owner, ttl_seconds, expected_generation, request_digest):
        if not all(isinstance(v, str) and v.strip() for v in (project_id, workflow_id, job_id, owner, request_digest)):
            raise ValueError("missing job identity")
        with self._transaction() as db:
            deadline = self._deadline(ttl_seconds)
            db.execute("INSERT OR IGNORE INTO policy VALUES (?,?,0,0)", (project_id, workflow_id))
            state = db.execute("SELECT stopped, generation FROM policy WHERE project=? AND workflow=?", (project_id, workflow_id)).fetchone()
            if state != (0, expected_generation):
                raise LeaseConflict("STOP or generation changed")
            row = db.execute("SELECT digest,fence,expires,event,generation FROM jobs WHERE project=? AND workflow=? AND job=?",
                             (project_id, workflow_id, job_id)).fetchone()
            fence = 1
            if row:
                digest, fence, expires, event, generation = row
                if digest != request_digest or event is not None or (expires > self.clock() and generation == expected_generation):
                    raise LeaseConflict("conflicting, completed, or leased job")
                fence += 1
            db.execute("""INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,NULL) ON CONFLICT(project,workflow,job)
                          DO UPDATE SET owner=excluded.owner, fence=excluded.fence,
                          generation=excluded.generation, expires=excluded.expires""",
                       (project_id, workflow_id, job_id, request_digest, owner, fence, expected_generation, deadline))
            return Lease(project_id, workflow_id, job_id, owner, fence, expected_generation)

    def _owned_job(self, db, lease):
        row = db.execute("""SELECT j.event, j.expires FROM jobs j JOIN policy p ON p.project=j.project AND p.workflow=j.workflow
                            WHERE j.project=? AND j.workflow=? AND j.job=? AND j.owner=? AND j.fence=? AND j.generation=?
                            AND p.generation=j.generation AND p.stopped=0""",
                         (lease.project_id, lease.workflow_id, lease.job_id, lease.owner, lease.fence, lease.generation)).fetchone()
        if row is None:
            raise LeaseConflict("stale lease")
        return row

    def heartbeat(self, lease, ttl_seconds):
        with self._transaction() as db:
            event, expires = self._owned_job(db, lease)
            if event is not None or expires <= self.clock():
                raise LeaseConflict("expired or completed job")
            db.execute("UPDATE jobs SET expires=? WHERE project=? AND workflow=? AND job=?",
                       (self._deadline(ttl_seconds), lease.project_id, lease.workflow_id, lease.job_id))

    def complete(self, lease, event_id, envelope):
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError("missing event identity")
        encoded = json.dumps(envelope, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
        with self._transaction() as db:
            previous, expires = self._owned_job(db, lease)
            if previous is not None:
                if previous == event_id and db.execute("SELECT envelope FROM outbox WHERE event=?", (event_id,)).fetchone() == (encoded,):
                    return
                raise LeaseConflict("completion conflict")
            if expires <= self.clock():
                raise LeaseConflict("expired lease")
            db.execute("INSERT INTO outbox(event,envelope) VALUES(?,?)", (event_id, encoded))
            db.execute("UPDATE jobs SET event=? WHERE project=? AND workflow=? AND job=?", (event_id, lease.project_id, lease.workflow_id, lease.job_id))

    def pending(self, limit=100):
        if type(limit) is not int or limit <= 0:
            raise ValueError("expected positive limit")
        with self._connection() as db:
            return [(event, json.loads(envelope)) for event, envelope in db.execute(
                "SELECT event,envelope FROM outbox WHERE acknowledged=0 ORDER BY rowid LIMIT ?", (limit,))]

    def acknowledge(self, event_id):
        with self._transaction() as db:
            return bool(db.execute("UPDATE outbox SET acknowledged=1 WHERE event=?", (event_id,)).rowcount)
