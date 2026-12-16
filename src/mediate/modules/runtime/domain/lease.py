"""Lease value returned to the worker that owns the local attempt."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Lease:
    project_id: str
    workflow_id: str
    job_id: str
    owner: str
    fence: int
    generation: int


class LeaseConflict(ValueError):
    """The job is stopped, terminal, or held by another attempt."""
