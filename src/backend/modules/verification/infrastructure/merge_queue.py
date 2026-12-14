"""Durable, single-writer GitHub merge outbox. Never hold a transaction during HTTP."""
from contextlib import contextmanager

from psycopg.types.json import Jsonb

from modules.project.infrastructure.workflow_queries import lock_merge_authority


class MergeQueue:
    def __init__(self, connect):
        self.connect = connect

    @contextmanager
    def elected(self):
        with self.connect() as db:
            db.autocommit = True
            if db.execute("SELECT pg_try_advisory_lock(1733795847, 31)").fetchone()[0]:
                yield db
            else:
                yield None

    def take(self, db, workflows, *, actions=False):
        row = db.execute("""
            SELECT project_id, workflow_id, request_id, review_result, merge_result
            FROM preflight_runs
            WHERE workflow_id = ANY(%s) AND merge_result IS NOT NULL
              AND merge_result->>'state' IN ('waiting','dispatching','reconciling','promoting')
              AND (merge_result->>'state'='waiting' OR (merge_result ? 'action_run') = %s)
              AND (merge_checked_at IS NULL OR merge_checked_at < clock_timestamp() - interval '20 seconds')
            ORDER BY merge_checked_at NULLS FIRST, created_at LIMIT 1
        """, (list(workflows), actions)).fetchone()
        if row:
            db.execute("""UPDATE preflight_runs SET merge_checked_at=clock_timestamp()
                WHERE (project_id, workflow_id, request_id)=(%s,%s,%s)""", row[:3])
            return row[:3], row[3]["context"], row[4]

    def action_item(self, db, workflow, run, report):
        # Caller holds the same advisory lock as the App worker. Replays can
        # only inspect their own dispatch, never acquire another request.
        row = db.execute("""SELECT project_id, workflow_id, request_id, review_result, merge_result
            FROM preflight_runs WHERE workflow_id=%s AND merge_result->>'action_run'=%s""",
                         (workflow, run)).fetchone()
        if row:
            if not report or row[4]["state"] not in ("dispatching", "reconciling"):
                return None
            return row[:3], row[3]["context"], row[4]
        if report:
            return None
        return self.take(db, [workflow], actions=True)

    def persist(self, db, key, previous, result, revision=None):
        with db.transaction():
            if revision is not None:
                digest, generation = db.execute("""SELECT token_digest, stop_generation FROM preflight_runs
                    WHERE (project_id,workflow_id,request_id)=(%s,%s,%s)""", key).fetchone()
                if not lock_merge_authority(db, *key[:2], digest, generation, revision):
                    raise ValueError("merge authorization expired")
            if db.execute("""UPDATE preflight_runs SET merge_result=%s, merge_checked_at=clock_timestamp()
                    WHERE (project_id,workflow_id,request_id)=(%s,%s,%s) AND merge_result=%s""",
                          (Jsonb(result), *key, Jsonb(previous))).rowcount != 1:
                raise ValueError("stale merge dispatch")
