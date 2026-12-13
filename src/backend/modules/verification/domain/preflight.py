"""Preflight admission, replay and scheduling limits."""
from __future__ import annotations

from dataclasses import dataclass
import re
from uuid import UUID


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


def validate_limits(parallel: int, per_project: int, lease: int) -> None:
    if not 1 <= per_project <= parallel <= 32 or lease < 1:
        raise ValueError("invalid preflight queue limits")


def validate_request_id(request_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
        raise ValueError("invalid preflight request ID")


def validate_replay(existing: dict, branch: str, commit: str) -> None:
    if (existing["branch"], existing["commit"]) != (branch, commit):
        raise ValueError("preflight request ID already used for another input")


def require_active_workflow(workflow: tuple[bool, int] | None) -> None:
    if workflow is None or workflow[0]:
        raise ValueError("preflight unavailable while workflow is stopped")


def require_queue_capacity(count: int) -> None:
    if count >= 32:
        raise ValueError("project preflight queue is full")
