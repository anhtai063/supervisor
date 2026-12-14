"""Public queue operations and the executor injection point for integration tests."""
import subprocess

from modules.onboarding.application.setup_jobs import QueueFull
from modules.onboarding.infrastructure.setup_jobs import (
    JobCancelled, JobLimitExceeded, JobLimits, cancel, discover, enqueue, execute,
    process_next, queue_limit, raise_if_cancelled, reconcile_interrupted, run_one,
)

__all__ = [
    "JobCancelled", "JobLimitExceeded", "JobLimits", "QueueFull", "cancel",
    "discover", "enqueue", "execute", "patch_execute", "process_next",
    "queue_limit", "raise_if_cancelled", "reconcile_interrupted", "run_one",
    "subprocess",
]


def patch_execute(monkeypatch, replacement):
    """Inject into the namespace used by the real worker and process_next."""
    from modules.onboarding.infrastructure import setup_jobs

    monkeypatch.setattr(setup_jobs, "execute", replacement)
