"""Managed report execution using a verifier provisioned for each workflow."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import asdict, dataclass, replace
from types import MappingProxyType
from uuid import UUID, uuid4

import rules
from decision_context import DecisionContext
from managed_report_storage import ManagedReportClaim, ManagedReportStorage
from project_routing import ProjectWorkflow
from task_manifest import FULL_OID, ManifestError, TaskEvidence, TaskManifest, TaskSelection
from verifier import Verifier


@dataclass(frozen=True, slots=True)
class WorkflowExecution:
    verifier: Verifier
    manifest: TaskManifest | None
    budget_limit: int
    review_timeout: float


class ManagedWorkflowOperations:
    def __init__(self, store: ManagedReportStorage, executions: dict[tuple[UUID, UUID], WorkflowExecution]):
        self._store = store
        self._executions = MappingProxyType(dict(executions))
        self._owner = uuid4()
        self._running: set[asyncio.Task] = set()
        self._authority = None

    async def reconcile_startup(self) -> None:
        self._authority = await asyncio.to_thread(self._store.acquire_runtime_owner)
        try:
            await asyncio.to_thread(self._store.reconcile_startup)
        except BaseException:
            self._authority.close()
            self._authority = None
            raise

    async def drain(self) -> None:
        try:
            await asyncio.gather(*tuple(self._running), return_exceptions=True)
        finally:
            if self._authority is not None:
                self._authority.close()
                self._authority = None

    async def report_and_wait(self, context: ProjectWorkflow, request_id: str, summary: str, commit: str,
                              test_output: str, *, task_id: str | None, manifest_revision: int | None) -> str:
        scope = (context.project.id, context.workflow_id)
        execution = self._executions.get(scope)
        if execution is None:
            raise ValueError("workflow execution is unavailable")
        if not FULL_OID.fullmatch(commit):
            raise ValueError("managed reports require a full commit SHA")
        if (task_id is None) != (manifest_revision is None):
            raise ValueError("task ID and manifest revision must be supplied together")
        selection = TaskSelection(task_id, manifest_revision) if task_id is not None else None
        payload = [summary, commit, test_output, task_id, manifest_revision]
        fingerprint = hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
        record = await asyncio.to_thread(self._store.register, *scope, request_id, fingerprint)
        if record.state == "finalized":
            return json.dumps(record.response)
        claim = await asyncio.to_thread(self._store.claim, *scope, request_id, self._owner)
        if claim is None:
            record = await asyncio.to_thread(self._store.status, *scope, request_id)
            if record.state == "finalized":
                return json.dumps(record.response)
            return await self.get_report_status(context, request_id)
        task = asyncio.create_task(self._run(context, execution, claim, commit, summary, selection))
        self._running.add(task)
        task.add_done_callback(self._complete)
        return await asyncio.shield(task)

    def _complete(self, task: asyncio.Task) -> None:
        self._running.discard(task)
        if not task.cancelled():
            task.exception()

    async def _run(self, context, execution, claim, commit, summary, selection) -> str:
        try:
            return await self._process(context, execution, claim, commit, summary, selection)
        except (Exception, asyncio.CancelledError):
            await asyncio.to_thread(self._store.interrupt, claim)
            raise

    async def _process(self, context: ProjectWorkflow, execution: WorkflowExecution, claim: ManagedReportClaim,
                       commit: str, summary: str, selection: TaskSelection | None) -> str:
        verifier = execution.verifier
        stop = not await asyncio.to_thread(self._store.claim_is_active, claim)
        client_blocked = "Client reported a blocker." if summary.strip().startswith("BLOCKED:") else None
        result = None
        completed = None
        if not stop and not client_blocked:
            if selection is not None:
                if execution.manifest is None:
                    raise ManifestError("workflow has no approved task manifest")
                completed = await asyncio.to_thread(
                    verifier.validate_task_commit, execution.manifest, selection, commit,
                )
            result = await asyncio.to_thread(verifier.verify, commit)
        decision = rules.decide(
            stop=stop, round_no=1, max_rounds=1, max_same_error=3, result=result,
            prev_signature=None, prev_same_count=0, blocked_reason=client_blocked,
        )
        manifest = execution.manifest
        profile = verifier.coverage_profile()
        evidence = None
        test_passed = (result is not None and result.status == "pass" and result.phase == "test"
                       and result.exit_code == 0 and not result.timed_out and result.resolved_commit == commit)
        if test_passed and completed is not None:
            evidence = asdict(TaskEvidence(manifest.revision, manifest.digest, completed.task_id,
                                         completed.revision, commit, profile))
        if decision.verdict == "done":
            try:
                if manifest is None or not test_passed:
                    raise ManifestError("Managed completion requires an approved manifest and canonical test PASS")
                prior = await asyncio.to_thread(
                    self._store.coverage_evidence, claim.project_id, claim.workflow_id, manifest.digest, profile,
                )
                markers = await asyncio.to_thread(verifier.coverage_snapshot, manifest, commit)
                covered = set()
                for item in prior + ([evidence] if evidence else []):
                    marker = (item["task_id"], item["task_revision"])
                    if marker in markers and await asyncio.to_thread(
                        verifier.marker_on_lineage, item["commit_oid"], commit, marker,
                    ):
                        covered.add(marker)
                missing = [task.task_id for task in manifest.tasks
                           if task.required and (task.task_id, task.revision) not in covered]
                if missing:
                    decision = replace(decision, verdict="continue", rule="coverage_gap",
                                       assessment="Missing PASS evidence for: " + ", ".join(missing),
                                       next_instruction="Report the original completion commit for each missing task.")
            except ManifestError:
                decision = replace(decision, verdict="blocked", rule="coverage_invalid",
                                   assessment="Managed manifest coverage is not established.",
                                   next_instruction=rules._HALT)
        if result is not None:
            facts = DecisionContext(
                context.project.key, commit, decision.rule, result.status, result.phase, result.exit_code,
                result.timed_out, result.diagnostic_code,
                execution.manifest.revision if execution.manifest else None,
                execution.manifest.digest if execution.manifest else None,
                completed.task_id if completed else None,
            )
            verification = {**asdict(facts), "resolved_commit": result.resolved_commit}
            review = None
            if result.resolved_commit == commit and decision.rule in {"next_task", "fix_failure"}:
                envelope = {**asdict(facts), "project_id": str(context.project.id),
                            "workflow_id": str(context.workflow_id)}
                digest = hashlib.sha256(json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode())
                review = {"decision_id": uuid4().hex, "request_id": claim.request_id, "context": envelope,
                          "context_digest": digest.hexdigest(),
                          "expires_ms": int((time.time() + execution.review_timeout) * 1000)}
            reserved = await asyncio.to_thread(
                self._store.publish_verification, claim, verification, review, execution.budget_limit,
            )
            if reserved:
                end = time.monotonic() + execution.review_timeout
                while time.monotonic() < end and await asyncio.to_thread(self._store.claim_is_active, claim):
                    action = await asyncio.to_thread(self._store.review_action, claim)
                    if action is not None:
                        decision = rules.apply_delegation(decision, action) or decision
                        break
                    await asyncio.sleep(0.1)
        response = {key: getattr(decision, key) for key in ("verdict", "assessment", "next_instruction")}
        if not await asyncio.to_thread(self._store.finalize, claim, response, evidence=evidence):
            raise RuntimeError("report finalization could not be confirmed")
        record = await asyncio.to_thread(
            self._store.status, claim.project_id, claim.workflow_id, claim.request_id,
        )
        return json.dumps(record.response)

    async def get_report_status(self, context: ProjectWorkflow, request_id: str) -> str:
        scope = (context.project.id, context.workflow_id)
        record = await asyncio.to_thread(self._store.status, *scope, request_id)
        stop = await asyncio.to_thread(self._store.stop_active, *scope)
        return json.dumps({"request_id": request_id, "status": record.state if record else "unknown_request",
                           "stop_active": stop, "result": record.response if record else None})

    async def list_pending_decisions(self, context: ProjectWorkflow) -> str:
        rows = await asyncio.to_thread(self._store.pending_reviews, context.project.id, context.workflow_id)
        return json.dumps(rows)

    async def submit_review(self, context: ProjectWorkflow, decision_id: str, submission_id: str,
                            context_digest: str, action: str) -> str:
        accepted = await asyncio.to_thread(
            self._store.submit_review, context.project.id, context.workflow_id, decision_id, context_digest,
            {"submission_id": submission_id, "action": action},
        )
        if not accepted:
            raise ValueError("review is unavailable")
        return json.dumps({"decision_id": decision_id, "status": "accepted"})
