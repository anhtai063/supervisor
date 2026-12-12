from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

@dataclass
class VerifyResult:
    status: str                       # "pass" | "fail" | "error"
    phase: Optional[str] = None       # "build" | "test" | "commit" | "git" | "tasks" | "config" | "internal"
    exit_code: Optional[int] = None
    timed_out: bool = False
    log_tail: str = ""
    signature: Optional[str] = None
    duration_sec: float = 0.0
    resolved_commit: Optional[str] = None
    tasks_md: Optional[str] = None    # nội dung TASKS.md tại commit (chỉ khi pass)
    diagnostic_code: Optional[str] = None
    test_details: dict | None = None

    def diagnostic(self) -> dict:
        phases = {"build", "test", "commit", "git", "tasks", "config", "internal"}
        codes = {"commit_invalid", "test_command_missing", "command_invalid", "git_resolve_failed",
                 "git_worktree_add_failed", "git_remote_mismatch", "git_branch_invalid",
                 "git_commit_outside_branch", "git_fetch_failed", "tasks_unavailable", "verifier_internal_error",
                 "build_failed", "test_failed", "build_timeout", "test_timeout", "isolation_unavailable",
                 "git_export_failed"}
        return {
            "status": self.status if self.status in {"pass", "fail", "error"} else "error",
            "phase": self.phase if self.phase in phases else None,
            "exit_code": self.exit_code if type(self.exit_code) is int else None,
            "timed_out": self.timed_out is True,
            "code": self.diagnostic_code if self.diagnostic_code in codes else None,
        }

    def report_diagnostic(self, safe_text=None) -> dict | None:
        if self.test_details is None or self.resolved_commit is None:
            return None
        details = self.test_details
        if safe_text is not None:
            details = {**details, "failures": [
                item for item in details["failures"] if all(safe_text(arg) for arg in item["rerun_argv"])
            ]}
        return {**self.diagnostic(), "commit": self.resolved_commit, "cwd": ".", **details}
