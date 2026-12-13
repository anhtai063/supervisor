"""Setup job eligibility, execution and completion decisions."""
from dataclasses import dataclass
from uuid import UUID


class QueueFull(ValueError):
    """Too many jobs are waiting; the caller should retry later."""


def validate_step(step):
    if type(step) is not int or step not in (2, 3, 4, 6):
        raise ValueError('step not implemented')


def eligible_revision(rows, step):
    if len(rows) != 8 or any(state != 'passed' for number, state, _ in rows if number < step):
        raise ValueError('previous steps incomplete')
    _, state, revision = rows[step - 1]
    if state not in ('pending', 'failed'):
        raise ValueError('step unavailable')
    return revision


def enqueue(step, *, lock_steps, has_profile, has_agent, has_active_job, lock_queue,
            queue_limit, queued_count, create_job):
    validate_step(step)
    revision = eligible_revision(lock_steps(), step)
    if step == 4 and not has_profile():
        raise ValueError('environment profile required')
    if step == 6 and not has_agent():
        raise ValueError('agent configuration required')
    # An invalidated step can look pending while its old job still runs.
    if has_active_job():
        raise ValueError('job active')
    # Always acquire the project step locks before the queue lock.
    lock_queue()
    cap = queue_limit()
    if queued_count() >= cap:
        raise QueueFull('queue full')
    return str(create_job(revision))


def cancel(*, lock_steps, cancel_queued, reset_step, request_cancellation, job_exists):
    lock_steps()
    row = cancel_queued()
    if row:
        step, revision = row
        reset_step(step, revision)
        return 'cancelled'
    if request_cancellation():
        return 'cancelling'
    if job_exists():
        raise ValueError('job is not active')
    raise LookupError('job not found')


@dataclass(frozen=True)
class JobOutcome:
    state: str
    evidence: dict
    cancelled: bool = False

    @classmethod
    def failed(cls, code):
        return cls('failed', {'error': code})

    @classmethod
    def cancellation(cls):
        return cls('failed', {'error': 'cancelled'}, cancelled=True)

    def finalize(self, cancel_requested):
        """An accepted cancellation wins even after the command has finished."""
        if cancel_requested and not self.cancelled:
            return self.cancellation()
        return self

    @property
    def step_state(self):
        return 'pending' if self.cancelled else self.state


@dataclass(frozen=True)
class SetupJob:
    ident: UUID
    project: UUID
    step: int
    revision: int
    remote: str
    branch: str
    profile: dict | None
    agent: dict | None


def process_next(*, lock_next, mark_running, run, lock_completion, record, advance):
    """Run one job under the caller's worker lock. The caller commits completion."""
    job = lock_next()
    if job is None:
        return None
    mark_running(job.ident)

    # A cancellation accepted while the command finished takes precedence.
    outcome = run(job)
    cancel_requested = lock_completion(job.project, job.ident)
    outcome = outcome.finalize(cancel_requested)
    changed = record(job, outcome)
    if changed and outcome.state == 'passed':
        advance(job.project, job.step)
    return job.ident, outcome.state


def execute_step(job, *, install, verify, checkout):
    if job.step == 4:
        return install(job.profile)
    if job.step == 6:
        return verify(job.agent)
    return checkout(job.step)
