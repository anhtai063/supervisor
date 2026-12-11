"""Durable, project-scoped build/test requests, separate from report decisions."""
from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb


@dataclass(frozen=True, slots=True)
class PreflightClaim:
    project: UUID
    workflow: UUID
    request: str
    branch: str
    commit: str
    profile: str
    fence: int

    @property
    def key(self):
        return self.project, self.workflow, self.request


class PreflightQueue:
    def __init__(self, dsn: str, *, parallel: int = 2, per_project: int = 1, lease: int = 30):
        if not 1 <= per_project <= parallel <= 32 or lease < 1:
            raise ValueError("invalid preflight queue limits")
        self.dsn, self.parallel, self.per_project, self.lease = dsn, parallel, per_project, lease

    def connect(self):
        return psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=5000")

    def register(self, key, digest, branch, commit, profile, *, review_request=None):
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key[2]):
            raise ValueError("invalid preflight request ID")
        with self.connect() as db:
            self._schedule_lock(db)
            existing = self._status(db, key)
            if existing:
                if (existing["branch"], existing["commit"]) != (branch, commit):
                    raise ValueError("preflight request ID already used for another input")
                if review_request is not None:
                    bound = db.execute("""
                        SELECT token_digest, review_request FROM preflight_runs
                        WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                    """, key).fetchone()
                    if bound is None or bound != (digest, review_request):
                        raise ValueError("request ID is already bound to another review submission")
                return existing
            workflow = db.execute("""
                SELECT stop_active, stop_generation FROM project_workflows
                WHERE (project_id, id) = (%s, %s) FOR SHARE
            """, key[:2]).fetchone()
            if workflow is None or workflow[0]:
                raise ValueError("preflight unavailable while workflow is stopped")
            count = db.execute("""
                SELECT count(*) FROM preflight_runs WHERE project_id = %s AND state <> 'finished'
            """, (key[0],)).fetchone()[0]
            if count >= 32:
                raise ValueError("project preflight queue is full")
            db.execute("""
                INSERT INTO preflight_runs
                    (project_id, workflow_id, request_id, token_digest, branch, commit_sha, profile, stop_generation,
                     review_request)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (*key, digest, branch, commit, profile, workflow[1],
                  Jsonb(review_request) if review_request is not None else None))
            return self._status(db, key)

    def status(self, key):
        with self.connect() as db:
            return self._status(db, key) or {"request_id": key[2], "status": "unknown_request"}

    def submission_status(self, key):
        with self.connect() as db:
            row = db.execute("""
                SELECT state, result, review_result FROM preflight_runs
                WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                  AND review_request IS NOT NULL
            """, key).fetchone()
        if row is None:
            return {"request_id": key[2], "status": "unknown_request"}
        state, preflight, review = row
        if review is None and state == "finished":
            state = "publishing"
        return {"request_id": key[2], "status": state, "preflight": preflight, "review": review}

    def pending_submission(self):
        # Only the elected runtime runs one submission dispatcher.
        with self.connect() as db:
            return db.execute("""
                SELECT project_id, workflow_id, request_id, review_request, result
                FROM preflight_runs
                WHERE state = 'finished' AND review_request IS NOT NULL AND review_result IS NULL
                ORDER BY created_at, project_id, workflow_id, request_id LIMIT 1
            """).fetchone()

    def finish_submission(self, key, result):
        with self.connect() as db:
            db.execute("""
                UPDATE preflight_runs SET review_result = %s
                WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                  AND state = 'finished' AND review_request IS NOT NULL AND review_result IS NULL
            """, (Jsonb(result), *key))

    def review_status(self, key):
        with self.connect() as db:
            row = db.execute("""
                SELECT q.branch, q.commit_sha, q.profile, q.result
                FROM preflight_runs q
                JOIN project_workflows w ON (w.project_id, w.id) = (q.project_id, q.workflow_id)
                JOIN project_tokens t ON (t.project_id, t.digest) = (q.project_id, q.token_digest)
                WHERE (q.project_id, q.workflow_id, q.request_id) = (%s, %s, %s)
                  AND q.state = 'finished' AND NOT w.stop_active AND w.stop_generation = q.stop_generation
                  AND t.role = 'agent' AND t.revoked_at IS NULL
            """, key).fetchone()
            if row is None:
                return None
            return dict(zip(("request_id", "branch", "commit", "profile", "result"), (key[2], *row)))

    @staticmethod
    def _status(db, key):
        row = db.execute("""
            SELECT branch, commit_sha, profile, state, result FROM preflight_runs
            WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
        """, key).fetchone()
        if row:
            return dict(zip(("request_id", "branch", "commit", "profile", "status", "result"), (key[2], *row)))
        return None

    @staticmethod
    def _schedule_lock(db):
        db.execute("SELECT pg_advisory_xact_lock(1733795846, 19)")

    def claim(self):
        with self.connect() as db:
            self._schedule_lock(db)
            db.execute("""
                UPDATE preflight_runs q SET state = 'finished', lease_until = NULL,
                  result = jsonb_build_object('status', 'error', 'code',
                    CASE WHEN q.fence >= 3 AND q.lease_until <= clock_timestamp()
                         THEN 'lease_attempts_exhausted' ELSE 'authorization_or_stop' END)
                FROM project_workflows w
                WHERE (q.project_id, q.workflow_id) = (w.project_id, w.id)
                  AND (q.state = 'queued' OR (q.state = 'running' AND q.lease_until <= clock_timestamp()))
                  AND (w.stop_active OR w.stop_generation <> q.stop_generation
                       OR NOT EXISTS (SELECT 1 FROM project_tokens t WHERE t.digest = q.token_digest
                           AND t.project_id = q.project_id AND t.role = 'agent' AND t.revoked_at IS NULL)
                       OR (q.fence >= 3 AND q.lease_until <= clock_timestamp()))
            """)
            if db.execute("""
                SELECT count(*) FROM preflight_runs WHERE state = 'running' AND lease_until > clock_timestamp()
            """).fetchone()[0] >= self.parallel:
                return None
            row = db.execute("""
                WITH candidate AS (
                    SELECT q.project_id, q.workflow_id, q.request_id
                    FROM preflight_runs q
                    WHERE (q.state = 'queued' OR (q.state = 'running' AND q.lease_until <= clock_timestamp()))
                      AND (SELECT count(*) FROM preflight_runs r WHERE r.project_id = q.project_id
                           AND r.state = 'running' AND r.lease_until > clock_timestamp()) < %s
                    ORDER BY q.created_at, q.project_id, q.workflow_id, q.request_id
                    LIMIT 1 FOR UPDATE
                )
                UPDATE preflight_runs q SET state = 'running', fence = q.fence + 1,
                    lease_until = clock_timestamp() + make_interval(secs => %s)
                FROM candidate c WHERE (q.project_id, q.workflow_id, q.request_id) =
                    (c.project_id, c.workflow_id, c.request_id)
                RETURNING q.project_id, q.workflow_id, q.request_id, q.branch, q.commit_sha, q.profile, q.fence
            """, (self.per_project, self.lease)).fetchone()
            return PreflightClaim(*row) if row else None

    def renew(self, claim):
        return self._update(claim, "lease_until = clock_timestamp() + make_interval(secs => %s)", (self.lease,))

    def finish(self, claim, result):
        return self._update(claim, "state = 'finished', lease_until = NULL, result = %s", (Jsonb(result),))

    def _update(self, claim, assignment, values):
        with self.connect() as db:
            # Hold STOP and token rows until the fenced write commits.
            permitted = db.execute("""
                SELECT 1 FROM preflight_runs q JOIN project_workflows w
                  ON (q.project_id, q.workflow_id) = (w.project_id, w.id)
                JOIN project_tokens t ON t.digest = q.token_digest AND t.project_id = q.project_id
                WHERE (q.project_id, q.workflow_id, q.request_id) = (%s, %s, %s)
                  AND NOT w.stop_active AND w.stop_generation = q.stop_generation
                  AND t.role = 'agent' AND t.revoked_at IS NULL FOR SHARE OF w, t
            """, claim.key).fetchone()
            if permitted is None:
                return False
            return db.execute(f"""
                UPDATE preflight_runs SET {assignment}
                WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                  AND state = 'running' AND fence = %s AND lease_until > clock_timestamp()
            """, (*values, *claim.key, claim.fence)).rowcount == 1
