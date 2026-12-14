"""Single-workflow ReportStore subset for sequential pre-verification scenarios."""
from copy import deepcopy

from modules.workflow.domain import report


class MemoryReportStore:
    """Fresh workflow only. No imported rows, concurrent writers or result publishing."""

    def __init__(self, project_id, workflow_id):
        self.scope = project_id, workflow_id
        self.records = {}
        self.digests = {}
        self.stopped = False
        self.rounds = 0

    def register(self, project_id, workflow_id, request_id, fingerprint, *, old_digest=None):
        report.validate_request_id(request_id)
        report.validate_fingerprint(fingerprint)
        if (project_id, workflow_id) != self.scope:
            raise ValueError("workflow is unavailable")
        digest = bytes.fromhex(fingerprint)
        existing = self.digests.setdefault(request_id, digest)
        report.validate_replay(existing, digest, False, old_digest)
        return deepcopy(self.records.setdefault(request_id, report.ManagedReportRecord("queued", None)))

    def imported_replay(self, project_id, workflow_id, request_id, fingerprint):
        report.validate_request_id(request_id)
        return None

    def status(self, project_id, workflow_id, request_id):
        report.validate_request_id(request_id)
        if (project_id, workflow_id) == self.scope:
            return deepcopy(self.records.get(request_id))
        return None

    def set_stop(self, project_id, workflow_id, active):
        if (project_id, workflow_id) != self.scope:
            return False
        self.stopped = active
        return True

    def session_counters(self, project_id, workflow_id):
        if (project_id, workflow_id) != self.scope:
            raise ValueError("workflow is unavailable")
        return self.rounds, None, 0

    def claim(self, project_id, workflow_id, request_id, owner):
        record = self.status(project_id, workflow_id, request_id)
        if self.stopped or record is None or record.state != "queued":
            return None
        if any(item.state == "running" for item in self.records.values()):
            return None
        self.records[request_id] = report.ManagedReportRecord("running", None)
        self.rounds += 1
        return report.ManagedReportClaim(project_id, workflow_id, request_id, owner, 1, self.rounds)

    def reject_for_stop(self, project_id, workflow_id, request_id):
        record = self.status(project_id, workflow_id, request_id)
        if not self.stopped or record is None or record.state != "queued":
            return None
        self.records[request_id] = report.ManagedReportRecord("finalized", report.STOP_RESPONSE.copy())
        self.rounds = 0
        return deepcopy(self.records[request_id])
