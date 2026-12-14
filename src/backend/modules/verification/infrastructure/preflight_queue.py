"""Durable, project-scoped build/test requests, separate from report decisions."""
from __future__ import annotations

import psycopg
from psycopg.types.json import Jsonb

from modules.project.infrastructure import sql_fragments, workflow_queries
from modules.verification.domain import preflight
from modules.verification.domain.preflight import PreflightClaim


class PreflightQueue:
    def __init__(self, dsn: str, *, parallel: int = 2, per_project: int = 1, lease: int = 30):
        preflight.validate_limits(parallel, per_project, lease)
        self.dsn, self.parallel, self.per_project, self.lease = dsn, parallel, per_project, lease

    def connect(self):
        return psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=5000")

    def register(self, key, digest, branch, commit, profile, *, review_request=None):
        preflight.validate_request_id(key[2])
        with self.connect() as db:
            self._schedule_lock(db)
            existing = self._status(db, key)
            if existing:
                preflight.validate_replay(existing, branch, commit)
                if review_request is not None:
                    bound = db.execute("""
                        SELECT token_digest, review_request FROM preflight_runs
                        WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                    """, key).fetchone()
                    if bound != (digest, review_request):
                        raise ValueError("request ID is already bound to another review submission")
                return existing
            workflow = workflow_queries.lock_for_preflight(db, key[:2])
            preflight.require_active_workflow(workflow)
            count = db.execute("""
                SELECT count(*) FROM preflight_runs WHERE project_id = %s AND state <> 'finished'
            """, (key[0],)).fetchone()[0]
            preflight.require_queue_capacity(count)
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
                SELECT state, result, review_result, merge_result FROM preflight_runs
                WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                  AND review_request IS NOT NULL
            """, key).fetchone()
        if row is None:
            return {"request_id": key[2], "status": "unknown_request"}
        state, result, review, merge = row
        if review is None and state == "finished":
            state = "publishing"
        response = {"request_id": key[2], "status": state, "preflight": result, "review": review}
        if merge is not None:
            response["merge"] = {k: merge[k] for k in ("state", "sha", "reason") if k in merge}
        return response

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
                UPDATE preflight_runs SET review_result = %s,
                    merge_result = CASE WHEN %s AND review_request #>> '{release,automatic}' = 'true'
                        THEN '{"state":"waiting"}'::jsonb END
                WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                  AND state = 'finished' AND review_request IS NOT NULL AND review_result IS NULL
            """, (Jsonb(result), result.get("status") == "ready", *key))

    def review_status(self, key):
        with self.connect() as db:
            row = db.execute(f"""
                SELECT q.branch, q.commit_sha, q.profile, q.result, q.review_request
                FROM preflight_runs q
                {sql_fragments.EVIDENCE_JOIN}
                WHERE (q.project_id, q.workflow_id, q.request_id) = (%s, %s, %s)
                  AND q.state = 'finished' AND {sql_fragments.PREFLIGHT_ALLOWED}
            """, key).fetchone()
            if row is None:
                return None
            result = dict(zip(("request_id", "branch", "commit", "profile", "result"), (key[2], *row[:4])))
            if row[4] and "release" in row[4]:
                result["release"] = row[4]["release"]
            return result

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
            db.execute(f"""
                UPDATE preflight_runs q SET state = 'finished', lease_until = NULL,
                  result = jsonb_build_object('status', 'error', 'code',
                    CASE WHEN q.fence >= 3 AND q.lease_until <= clock_timestamp()
                         THEN 'lease_attempts_exhausted' ELSE 'authorization_or_stop' END)
                {sql_fragments.EXPIRY_SCOPE}
                  AND (q.state = 'queued' OR (q.state = 'running' AND q.lease_until <= clock_timestamp()))
                  AND ({sql_fragments.PREFLIGHT_REVOKED}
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
            permitted = db.execute(f"""
                SELECT 1 FROM preflight_runs q {sql_fragments.AUTHORIZATION_JOIN}
                WHERE (q.project_id, q.workflow_id, q.request_id) = (%s, %s, %s)
                  AND {sql_fragments.PREFLIGHT_ALLOWED} {sql_fragments.AUTHORIZATION_LOCK}
            """, claim.key).fetchone()
            if permitted is None:
                return False
            return db.execute(f"""
                UPDATE preflight_runs SET {assignment}
                WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
                  AND state = 'running' AND fence = %s AND lease_until > clock_timestamp()
            """, (*values, *claim.key, claim.fence)).rowcount == 1
