from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
import re
from uuid import UUID

from modules.policy.domain import rules

_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_FINGERPRINT = re.compile(r"[a-f0-9]{64}")

STOP_RESPONSE = {
    "verdict": "blocked",
    "assessment": "Workflow STOP was activated during the report.",
    "next_instruction": rules.HALT_INSTRUCTION,
}


class ManagedReportConflict(ValueError):
    """The workflow already reserved this request ID for a different payload."""


def validate_request_id(request_id: str) -> None:
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        raise ValueError("invalid request ID")


def validate_fingerprint(fingerprint: str) -> None:
    if not isinstance(fingerprint, str) or not _FINGERPRINT.fullmatch(fingerprint):
        raise ValueError("invalid request fingerprint")


def validate_replay(existing: bytes, digest: bytes, imported: bool, old_digest: bytes | None) -> None:
    if existing != digest and not (imported and existing == old_digest):
        raise ManagedReportConflict("request ID already has a different payload")


class ReviewDisposition(Enum):
    REPLAY = auto()
    REJECT = auto()
    RECORD = auto()


def review_disposition(previous: dict | None, rule: str | None, active: bool, submission: dict) -> ReviewDisposition:
    if previous is not None:
        return ReviewDisposition.REPLAY if previous == submission else ReviewDisposition.REJECT
    probe = rules.Decision("continue", "", "", rule, None, 0)
    if not active or rules.apply_delegation(probe, submission["action"]) is None:
        return ReviewDisposition.REJECT
    return ReviewDisposition.RECORD


def keeps_session_open(verdict: str | None) -> bool:
    return verdict == "continue"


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
    round_no: int = 1
    prev_signature: str | None = None
    prev_same_count: int = 0
