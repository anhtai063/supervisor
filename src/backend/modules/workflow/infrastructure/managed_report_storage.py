"""PostgreSQL request state for previously authorized managed workflows."""
from __future__ import annotations

from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from modules.project.infrastructure import sql_fragments, workflow_queries

from modules.project.infrastructure.project_budget import ProjectBudget
from modules.workflow.domain import report
from modules.workflow.domain.report import (
    ManagedReportClaim,
    ManagedReportConflict as ManagedReportConflict,
    ManagedReportRecord,
)


class ManagedReportStorage:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def acquire_runtime_owner(self):
        """Hold a database-scoped session lock until managed work has drained."""
        db = psycopg.connect(self._dsn, autocommit=True)
        try:
            if not db.execute("SELECT pg_try_advisory_lock(%s)", (1733795847,)).fetchone()[0]:
                raise RuntimeError("managed PostgreSQL runtime already has an owner")
            return db
        except BaseException:
            db.close()
            raise

    @staticmethod
    def check_runtime_owner(authority) -> None:
        authority.execute("SELECT 1")

    _validate_request_id = staticmethod(report.validate_request_id)

    def register(self, project_id: UUID, workflow_id: UUID, request_id: str, fingerprint: str,
                 *, old_digest: bytes | None = None) -> ManagedReportRecord:
        self._validate_request_id(request_id)
        report.validate_fingerprint(fingerprint)
        key = (project_id, workflow_id, request_id)
        digest = bytes.fromhex(fingerprint)
        with psycopg.connect(self._dsn) as db:
            db.execute(
                "INSERT INTO managed_report_requests (project_id, workflow_id, request_id, fingerprint) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (project_id, workflow_id, request_id) DO NOTHING",
                (*key, digest),
            )
            # A second statement sees the winning insert if another transaction
            # reserved the request ID while this transaction was waiting.
            existing, state, response, imported = db.execute(
                "SELECT fingerprint, state, response, sqlite_replay FROM managed_report_requests "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s",
                key,
            ).fetchone()
            report.validate_replay(existing, digest, imported, old_digest)
            return ManagedReportRecord(state, response)

    def imported_replay(self, project_id: UUID, workflow_id: UUID, request_id: str,
                        fingerprint: bytes) -> ManagedReportRecord | None:
        self._validate_request_id(request_id)
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT state, response FROM managed_report_requests "
                "WHERE project_id=%s AND workflow_id=%s AND request_id=%s AND fingerprint=%s "
                "AND sqlite_replay AND state IN ('finalized', 'interrupted')",
                (project_id, workflow_id, request_id, fingerprint),
            ).fetchone()
        return ManagedReportRecord(*row) if row else None

    def status(self, project_id: UUID, workflow_id: UUID, request_id: str) -> ManagedReportRecord | None:
        self._validate_request_id(request_id)
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT state, response FROM managed_report_requests "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s",
                (project_id, workflow_id, request_id),
            ).fetchone()
        return ManagedReportRecord(*row) if row else None

    def set_stop(self, project_id: UUID, workflow_id: UUID, active: bool) -> bool:
        """Change STOP for one workflow authorized by the caller."""
        with psycopg.connect(self._dsn) as db:
            result = workflow_queries.update_stop(db, project_id, workflow_id, active)
        return result.rowcount == 1

    def stop_active(self, project_id: UUID, workflow_id: UUID) -> bool:
        with psycopg.connect(self._dsn) as db:
            row = workflow_queries.read_stop(db, project_id, workflow_id)
        if row is None:
            raise ValueError("workflow is unavailable")
        return row[0]

    def claim(self, project_id: UUID, workflow_id: UUID, request_id: str, owner: UUID) -> ManagedReportClaim | None:
        self._validate_request_id(request_id)
        with psycopg.connect(self._dsn) as db:
            # Claims within one workflow must observe each other's commits. The
            # row lock leaves other workflows independent.
            workflow = workflow_queries.lock_for_claim(db, project_id, workflow_id)
            if workflow is None or workflow[0]:
                return None
            # Only one request per workflow runs at a time, so the counters read here already
            # include every earlier finalized request. The round is counted exactly once, in the
            # same transaction that claims the request; replay, status and a refused claim never count.
            row = db.execute(
                "UPDATE managed_report_requests SET state = 'running', owner = %s, fence = fence + 1, "
                "stop_generation = %s, updated_at = now() "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s AND state = 'queued' "
                "AND NOT EXISTS (SELECT 1 FROM managed_report_requests "
                "WHERE project_id = %s AND workflow_id = %s AND state = 'running') RETURNING fence",
                (owner, workflow[1], project_id, workflow_id, request_id, project_id, workflow_id),
            ).fetchone()
            if row is None:
                return None
            round_no, signature, same_count = workflow_queries.advance_round(db, project_id, workflow_id)
            db.execute(
                "UPDATE managed_report_requests SET round_no = %s "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s",
                (round_no, project_id, workflow_id, request_id),
            )
        return ManagedReportClaim(project_id, workflow_id, request_id, owner, row[0],
                                  round_no, signature, same_count)

    def session_counters(self, project_id: UUID, workflow_id: UUID) -> tuple[int, str | None, int]:
        """Open-session round count, last failure signature and its consecutive count."""
        with psycopg.connect(self._dsn) as db:
            row = workflow_queries.read_session(db, project_id, workflow_id)
        if row is None:
            raise ValueError("workflow is unavailable")
        return row

    def reject_for_stop(self, project_id: UUID, workflow_id: UUID, request_id: str) -> ManagedReportRecord | None:
        """Answer a never-started request "blocked" while its workflow is stopped.

        Persist the halt instruction so clearing STOP cannot turn the same request ID into new work.
        """
        self._validate_request_id(request_id)
        with psycopg.connect(self._dsn) as db:
            workflow = workflow_queries.lock_for_stop(db, project_id, workflow_id)
            if workflow is None or not workflow[0]:
                return None
            row = db.execute(
                "UPDATE managed_report_requests SET state = 'finalized', response = %s, owner = NULL, "
                "evidence = NULL, fence = fence + 1, updated_at = now() "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s AND state = 'queued' "
                "RETURNING state, response", (Jsonb(report.STOP_RESPONSE), project_id, workflow_id, request_id),
            ).fetchone()
            if row:
                workflow_queries.close_session(db, project_id, workflow_id)  # a blocked answer ends the session
        return ManagedReportRecord(*row) if row else None

    def finalize(self, claim: ManagedReportClaim, response: dict, *, evidence: dict | None = None,
                 signature: str | None = None, same_count: int = 0) -> bool:
        """Publish a fenced result. Read status for the canonical response after STOP arbitration.

        The failure streak (signature, same_count) and the session close are written in the same
        transaction as the result: a final `continue` keeps the session open with that streak, any
        other final verdict (including STOP arbitration) closes it and resets both counters.
        """
        return self._finish(claim, "finalized", Jsonb(response), Jsonb(evidence) if evidence else None,
                            (signature, same_count))

    def interrupt(self, claim: ManagedReportClaim) -> bool:
        return self._finish(claim, "interrupted", None)

    def claim_is_active(self, claim: ManagedReportClaim) -> bool:
        """Check authority before proceeding from verification to review."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT 1 FROM managed_report_requests r "
                f"{sql_fragments.REPORT_JOIN} "
                "WHERE r.project_id = %s "
                "AND r.workflow_id = %s "
                "AND r.request_id = %s "
                "AND r.state = 'running' "
                "AND r.owner = %s "
                "AND r.fence = %s "
                f"AND {sql_fragments.REPORT_ALLOWED}",
                (claim.project_id, claim.workflow_id, claim.request_id, claim.owner, claim.fence),
            ).fetchone()
        return row is not None

    def publish_verification(self, claim: ManagedReportClaim, facts: dict, review: dict | None, limit: int | None) -> bool:
        key = (claim.project_id, claim.workflow_id, claim.request_id, claim.owner, claim.fence)
        with psycopg.connect(self._dsn) as db:
            workflow = workflow_queries.lock_for_verification(db, key[:2])
            if workflow is None:
                return False
            request = db.execute(
                "SELECT 1 FROM managed_report_requests WHERE (project_id, workflow_id, request_id, owner, fence) "
                "= (%s, %s, %s, %s, %s) AND state = 'running' AND verification IS NULL "
                "AND stop_generation = %s FOR UPDATE", (*key, workflow[0]),
            ).fetchone()
            if request is None:
                return False
            reserved = review is not None and ProjectBudget.reserve_in_transaction(db, claim.project_id, limit)
            db.execute(
                "UPDATE managed_report_requests SET verification = %s, review = %s "
                "WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)",
                (Jsonb(facts), Jsonb(review) if reserved else None, *key[:3]),
            )
            return reserved

    def pending_reviews(self, project_id: UUID, workflow_id: UUID) -> list[dict]:
        with psycopg.connect(self._dsn) as db:
            return [row[0] for row in db.execute(
                "SELECT r.review FROM managed_report_requests r "
                f"{sql_fragments.REPORT_JOIN} "
                "WHERE (r.project_id, r.workflow_id) = (%s, %s) "
                "AND r.state = 'running' "
                f"AND {sql_fragments.REPORT_ALLOWED} "
                "AND r.review_submission IS NULL "
                "AND (r.review->>'expires_ms')::bigint > extract(epoch FROM clock_timestamp()) * 1000",
                (project_id, workflow_id),
            )]

    def review_action(self, claim: ManagedReportClaim) -> str | None:
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT review_submission->>'action' FROM managed_report_requests "
                "WHERE (project_id, workflow_id, request_id, owner, fence) = (%s, %s, %s, %s, %s) "
                "AND state = 'running'", (claim.project_id, claim.workflow_id, claim.request_id, claim.owner, claim.fence),
            ).fetchone()
            return row[0] if row else None

    def submit_review(self, project_id: UUID, workflow_id: UUID, decision_id: str,
                      digest: str, submission: dict) -> bool:
        with psycopg.connect(self._dsn) as db:
            workflow = workflow_queries.lock_for_review(db, project_id, workflow_id)
            if workflow is None or workflow[0]:
                return False
            row = db.execute(
                "SELECT request_id, review_submission, review->'context'->>'hard_rule', "
                "(state = 'running' AND (review->>'expires_ms')::bigint > extract(epoch FROM clock_timestamp()) * 1000) "
                "FROM managed_report_requests WHERE (project_id, workflow_id) = (%s, %s) "
                "AND review->>'decision_id' = %s AND review->>'context_digest' = %s "
                "AND stop_generation = %s FOR UPDATE", (project_id, workflow_id, decision_id, digest, workflow[1]),
            ).fetchone()
            if row is None:
                return False
            request_id, previous, rule, active = row
            disposition = report.review_disposition(previous, rule, active, submission)
            if disposition is not report.ReviewDisposition.RECORD:
                return disposition is report.ReviewDisposition.REPLAY
            db.execute(
                "UPDATE managed_report_requests SET review_submission = %s "
                "WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)",
                (Jsonb(submission), project_id, workflow_id, request_id),
            )
            return True

    def _finish(self, claim: ManagedReportClaim, state: str, response: Jsonb | None,
                evidence: Jsonb | None = None, streak: tuple[str | None, int] = (None, 0)) -> bool:
        with psycopg.connect(self._dsn) as db:
            if state == "finalized":
                generation, = workflow_queries.lock_for_finalization(db, claim.project_id, claim.workflow_id) or (None,)
                stopped = Jsonb(report.STOP_RESPONSE)
            else:
                generation, stopped = None, None
            result = db.execute(
                "UPDATE managed_report_requests SET state = %s, "
                "response = CASE WHEN stop_generation <> %s THEN %s::jsonb ELSE %s::jsonb END, owner = NULL, "
                "evidence = CASE WHEN stop_generation = %s THEN %s::jsonb ELSE NULL END, "
                "fence = fence + 1, updated_at = now() "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s "
                "AND state = 'running' AND owner = %s AND fence = %s",
                (state, generation, stopped, response, generation, evidence, claim.project_id, claim.workflow_id,
                 claim.request_id,
                 claim.owner, claim.fence),
            )
            if result.rowcount != 1:
                return False
            if state == "finalized":
                # The workflow row is still locked: read the canonical (post-STOP) verdict.
                verdict, = db.execute(
                    "SELECT response->>'verdict' FROM managed_report_requests "
                    "WHERE project_id = %s AND workflow_id = %s AND request_id = %s",
                    (claim.project_id, claim.workflow_id, claim.request_id),
                ).fetchone()
                if report.keeps_session_open(verdict):
                    workflow_queries.record_streak(db, claim.project_id, claim.workflow_id, streak)
                else:
                    workflow_queries.close_session(db, claim.project_id, claim.workflow_id)
        return True

    def coverage_evidence(self, project_id: UUID, workflow_id: UUID, digest: str, profile: str) -> list[dict]:
        with psycopg.connect(self._dsn) as db:
            return [row[0] for row in db.execute(
                "SELECT evidence FROM managed_report_requests "
                "WHERE (project_id, workflow_id) = (%s, %s) AND state = 'finalized' "
                "AND evidence->>'manifest_digest' = %s AND evidence->>'profile' = %s",
                (project_id, workflow_id, digest, profile),
            )]

    def reconcile_startup(self) -> int:
        """Fence uncertain executions after the exclusive runtime owner has changed."""
        with psycopg.connect(self._dsn) as db:
            result = db.execute(
                "UPDATE managed_report_requests SET state = 'interrupted', owner = NULL, "
                "fence = fence + 1, updated_at = now() WHERE state = 'running'",
            )
        return result.rowcount
