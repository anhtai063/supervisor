"""PostgreSQL request state for previously authorized managed workflows."""
from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_FINGERPRINT = re.compile(r"[a-f0-9]{64}")


class ManagedReportConflict(ValueError):
    """The workflow already reserved this request ID for a different payload."""


@dataclass(frozen=True, slots=True)
class ManagedReportRecord:
    state: str
    response: dict | None


@dataclass(frozen=True, slots=True)
class ManagedReportClaim:
    project_id: UUID
    workflow_id: UUID
    request_id: str
    owner: UUID
    fence: int


class ManagedReportStorage:
    def __init__(self, dsn: str):
        self._dsn = dsn

    @staticmethod
    def _validate_request_id(request_id: str) -> None:
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise ValueError("invalid request ID")

    def register(self, project_id: UUID, workflow_id: UUID, request_id: str, fingerprint: str) -> ManagedReportRecord:
        self._validate_request_id(request_id)
        if not isinstance(fingerprint, str) or not _FINGERPRINT.fullmatch(fingerprint):
            raise ValueError("invalid request fingerprint")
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
            existing, state, response = db.execute(
                "SELECT fingerprint, state, response FROM managed_report_requests "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s",
                key,
            ).fetchone()
            if existing != digest:
                raise ManagedReportConflict("request ID already has a different payload")
            return ManagedReportRecord(state, response)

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
            result = db.execute(
                "UPDATE project_workflows SET stop_active = %s WHERE project_id = %s AND id = %s",
                (active, project_id, workflow_id),
            )
        return result.rowcount == 1

    def stop_active(self, project_id: UUID, workflow_id: UUID) -> bool:
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT stop_active FROM project_workflows WHERE project_id = %s AND id = %s",
                (project_id, workflow_id),
            ).fetchone()
        if row is None:
            raise ValueError("workflow is unavailable")
        return row[0]

    def claim(self, project_id: UUID, workflow_id: UUID, request_id: str, owner: UUID) -> ManagedReportClaim | None:
        self._validate_request_id(request_id)
        with psycopg.connect(self._dsn) as db:
            # Claims within one workflow must observe each other's commits. The
            # row lock leaves other workflows independent.
            workflow = db.execute(
                "SELECT stop_active FROM project_workflows WHERE project_id = %s AND id = %s FOR NO KEY UPDATE",
                (project_id, workflow_id),
            ).fetchone()
            if workflow is None or workflow[0]:
                return None
            row = db.execute(
                "UPDATE managed_report_requests SET state = 'running', owner = %s, fence = fence + 1, updated_at = now() "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s AND state = 'queued' "
                "AND NOT EXISTS (SELECT 1 FROM managed_report_requests "
                "WHERE project_id = %s AND workflow_id = %s AND state = 'running') RETURNING fence",
                (owner, project_id, workflow_id, request_id, project_id, workflow_id),
            ).fetchone()
        return ManagedReportClaim(project_id, workflow_id, request_id, owner, row[0]) if row else None

    def finalize(self, claim: ManagedReportClaim, response: dict) -> bool:
        return self._finish(claim, "finalized", Jsonb(response))

    def interrupt(self, claim: ManagedReportClaim) -> bool:
        return self._finish(claim, "interrupted", None)

    def _finish(self, claim: ManagedReportClaim, state: str, response: Jsonb | None) -> bool:
        with psycopg.connect(self._dsn) as db:
            result = db.execute(
                "UPDATE managed_report_requests SET state = %s, response = %s, owner = NULL, "
                "fence = fence + 1, updated_at = now() "
                "WHERE project_id = %s AND workflow_id = %s AND request_id = %s "
                "AND state = 'running' AND owner = %s AND fence = %s",
                (state, response, claim.project_id, claim.workflow_id, claim.request_id, claim.owner, claim.fence),
            )
        return result.rowcount == 1

    def reconcile_startup(self) -> int:
        """Fence uncertain executions after the exclusive runtime owner has changed."""
        with psycopg.connect(self._dsn) as db:
            result = db.execute(
                "UPDATE managed_report_requests SET state = 'interrupted', owner = NULL, "
                "fence = fence + 1, updated_at = now() WHERE state = 'running'",
            )
        return result.rowcount
