"""Allowlisted verification facts shared with a delegated reviewer."""

import hashlib
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class DecisionContext:
    scope_id: str
    commit_sha: str
    hard_rule: str
    verifier_status: str
    verifier_phase: str | None
    exit_code: int | None
    timed_out: bool
    diagnostic_code: str | None
    manifest_revision: int | None = None
    manifest_digest: str | None = None
    task_id: str | None = None

    def encoded(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.encoded().encode()).hexdigest()
