"""Managed report execution using a verifier provisioned for each workflow."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from types import MappingProxyType
from uuid import UUID, uuid4

from modules.policy.domain import rules
from modules.policy.domain.decision_context import DecisionContext
from modules.workflow.infrastructure.managed_report_storage import ManagedReportClaim, ManagedReportStorage
from modules.project.application.project_routing import ProjectWorkflow
from modules.policy.domain.task_manifest import (
    FULL_OID, ManifestError, TaskEvidence, TaskManifest, TaskSelection,
)
from modules.verification.application.verifier import COMMIT_RE, Verifier

log = logging.getLogger("supervisor.managed")
_LOST = "managed runtime lost ownership"


@dataclass(frozen=True, slots=True)
class WorkflowExecution:
    verifier: Verifier
    manifest: TaskManifest | None
    budget_limit: int | None
    review_timeout: float
    max_rounds: int = 10
    max_same_error: int = 3


class ManagedWorkflowOperations:
    def __init__(self, store: ManagedReportStorage, executions: dict[tuple[UUID, UUID], WorkflowExecution],
                 *, lock_check_sec: float = 2.0, cleanup_sec: float = 10.0, resolve_execution=None):
        self._store = store
        self._executions = MappingProxyType(dict(executions))
        self._owner = uuid4()
        self._running: set[asyncio.Task] = set()
        self._running_verifiers: dict[asyncio.Task, Verifier] = {}
        self._resolve_execution = resolve_execution
        self._authority = None
        self._lock_check_sec = lock_check_sec
        self._monitor: asyncio.Task | None = None
        self._lost = False
        self._drain_task: asyncio.Task | None = None
        self._cleanup_sec = cleanup_sec
        self._exit_handler: Callable[[], None] | None = None
        self._exit_task: asyncio.Task | None = None

    def set_exit_handler(self, handler: Callable[[], None] | None) -> None:
        """Called once, after bounded cleanup, when ownership is lost (D2-c). The host terminates the process."""
        self._exit_handler = handler

    def owns_runtime(self) -> bool:
        return self._authority is not None and not self._lost

    async def reconcile_startup(self) -> None:
        self._authority = await asyncio.to_thread(self._store.acquire_runtime_owner)
        try:
            await asyncio.to_thread(self._store.reconcile_startup)
        except BaseException:
            self._authority.close()
            self._authority = None
            raise
        self._monitor = asyncio.create_task(self._watch_ownership(self._authority))

    async def _watch_ownership(self, authority) -> None:
        """Detect loss of the lock session. The advisory lock lives exactly as long as that connection."""
        while True:
            await asyncio.sleep(self._lock_check_sec)
            try:
                await asyncio.to_thread(authority.execute, "SELECT 1")
            except Exception:  # noqa: BLE001 - any failure of the lock session means ownership is gone
                self._lose_ownership()
                return

    def _lose_ownership(self) -> None:
        """Fail closed: refuse new reports and kill in-flight verifications. There is no recovery in-process."""
        if self._lost:
            return
        self._lost = True
        log.error("managed_runtime_ownership_lost")  # fixed words: no DSN, path or exception text
        for execution in self._executions.values():
            execution.verifier.abort()
        for verifier in self._running_verifiers.values():
            verifier.abort()
        self._exit_task = asyncio.create_task(self._exit_after_cleanup())

    async def _exit_after_cleanup(self) -> None:
        """Bounded cleanup, then ask the host to terminate. In-flight work already sees `_lost`."""
        pending = tuple(self._running)
        if pending:
            _, unfinished = await asyncio.wait(pending, timeout=self._cleanup_sec)
            if unfinished:
                log.error("managed_runtime_cleanup_incomplete")  # fixed words only
        handler = self._exit_handler
        if handler is not None:
            try:
                handler()
            except Exception:  # noqa: BLE001 - the host must still be able to stop
                log.error("managed_runtime_exit_handler_failed")

    async def drain(self) -> None:
        if self._drain_task is None:
            self._drain_task = asyncio.create_task(self._finish_drain())
        await asyncio.shield(self._drain_task)

    async def _finish_drain(self) -> None:
        # Keep the ownership monitor and lock until the tracked reports settle.
        try:
            await asyncio.gather(*self._running, return_exceptions=True)
        finally:
            if self._monitor is not None:
                self._monitor.cancel()
                await asyncio.gather(self._monitor, return_exceptions=True)
                self._monitor = None
            if self._authority is not None:
                self._authority.close()
                self._authority = None

    async def report_and_wait(self, context: ProjectWorkflow, request_id: str, summary: str, commit: str,
                              test_output: str, *, task_id: str | None, manifest_revision: int | None) -> str:
        scope = (context.project.id, context.workflow_id)
        execution = self._executions.get(scope)
        if execution is None and self._resolve_execution is not None and not self._lost:
            execution = await asyncio.to_thread(self._resolve_execution, context)
        if execution is None:
            raise ValueError("workflow execution is unavailable")
        if self._lost:
            raise RuntimeError(_LOST)
        if self._drain_task is not None:
            raise RuntimeError("managed runtime is draining")
        if not COMMIT_RE.fullmatch(commit):
            raise ValueError("managed reports require a full commit SHA")
        if (task_id is None) != (manifest_revision is None):
            raise ValueError("task ID and manifest revision must be supplied together")
        selection = TaskSelection(task_id, manifest_revision) if task_id is not None else None
        payload = [summary, commit, test_output, task_id, manifest_revision]
        fingerprint = hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
        # Untasked R7 requests omitted the two trailing nulls. Only imported
        # terminal rows may match this fingerprint; new requests keep the managed format.
        old_digest = (hashlib.sha256(json.dumps(payload[:3], separators=(",", ":")).encode()).digest()
                      if selection is None else None)
        if not FULL_OID.fullmatch(commit):
            # An abbreviated commit may only retrieve a terminal imported
            # record. Never register, claim or verify it as managed work.
            record = await asyncio.to_thread(
                self._store.imported_replay, *scope, request_id,
                old_digest if old_digest is not None else bytes.fromhex(fingerprint),
            )
            if self._lost:
                raise RuntimeError(_LOST)
            if record is None:
                raise ValueError("managed reports require a full commit SHA")
            if record.state == "finalized":
                return json.dumps(record.response)
            return await self.get_report_status(context, request_id)
        task = asyncio.create_task(
            self._execute_report(context, execution, request_id, fingerprint, commit, summary, selection, old_digest),
        )
        self._running.add(task)
        task.add_done_callback(self._complete)
        return await asyncio.shield(task)

    async def _execute_report(self, context, execution, request_id, fingerprint, commit, summary, selection, old_digest) -> str:
        if self._lost:
            raise RuntimeError(_LOST)
        scope = (context.project.id, context.workflow_id)
        record = await asyncio.to_thread(self._store.register, *scope, request_id, fingerprint, old_digest=old_digest)
        if self._lost:
            raise RuntimeError(_LOST)
        if record.state == "finalized":
            return json.dumps(record.response)
        claim = await asyncio.to_thread(self._store.claim, *scope, request_id, self._owner)
        if claim is None:
            if self._lost:
                raise RuntimeError(_LOST)
            record = (await asyncio.to_thread(self._store.reject_for_stop, *scope, request_id)
                      or await asyncio.to_thread(self._store.status, *scope, request_id))
            if record.state == "finalized":
                return json.dumps(record.response)
            return await self.get_report_status(context, request_id)
        return await self._run(context, execution, claim, commit, summary, selection)

    def _complete(self, task: asyncio.Task) -> None:
        self._running.discard(task)
        self._running_verifiers.pop(task, None)
        if not task.cancelled():
            task.exception()

    async def _run(self, context, execution, claim, commit, summary, selection) -> str:
        try:
            if self._lost:
                raise RuntimeError(_LOST)
            return await self._process(context, execution, claim, commit, summary, selection)
        except ManifestError:
            await asyncio.to_thread(self._store.interrupt, claim)
            if self._lost:
                raise RuntimeError(_LOST) from None
            raise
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
        # Hard-rule order is unchanged (STOP, client blocker, round limit). The round limit is
        # decided from the durable counter before any verification, evidence or LLM spend.
        if rules.needs_verification(stop=stop, round_no=claim.round_no, max_rounds=execution.max_rounds,
                                    blocked_reason=client_blocked):
            if self._lost:
                raise RuntimeError(_LOST)
            self._running_verifiers[asyncio.current_task()] = verifier
            if selection is not None:
                if execution.manifest is None:
                    raise ManifestError("workflow has no approved task manifest")
                completed = await asyncio.to_thread(
                    verifier.validate_task_commit, execution.manifest, selection, commit,
                )
            if self._lost:
                raise RuntimeError(_LOST)
            result = await asyncio.to_thread(verifier.verify, commit)
            if self._lost:
                raise RuntimeError(_LOST)  # result of an aborted or unowned run is never used
        decision = rules.decide(
            stop=stop, round_no=claim.round_no, max_rounds=execution.max_rounds,
            max_same_error=execution.max_same_error, result=result,
            prev_signature=claim.prev_signature, prev_same_count=claim.prev_same_count,
            blocked_reason=client_blocked,
        )
        streak = (decision.last_signature, decision.same_count)
        manifest = execution.manifest
        evidence = None
        test_passed = (result is not None and result.status == "pass" and result.phase == "test"
                       and result.exit_code == 0 and not result.timed_out and result.resolved_commit == commit)
        profile = verifier.managed_coverage_profile() if test_passed else None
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
                                   next_instruction=rules.HALT_INSTRUCTION)
        if self._lost:
            raise RuntimeError(_LOST)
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
                while (time.monotonic() < end and not self._lost
                       and await asyncio.to_thread(self._store.claim_is_active, claim)):
                    action = await asyncio.to_thread(self._store.review_action, claim)
                    if action is not None:
                        decision = rules.apply_delegation(decision, action) or decision
                        break
                    await asyncio.sleep(0.1)
                if self._lost:
                    raise RuntimeError(_LOST)  # reviewer wait is cancelled; the reservation already made stays charged
        if self._lost:
            raise RuntimeError(_LOST)
        response = {key: getattr(decision, key) for key in ("verdict", "assessment", "next_instruction")}
        if result is not None and decision.rule != "stop":
            diagnostic = result.report_diagnostic()
            if diagnostic is not None:
                response["verification"] = diagnostic
        if not await asyncio.to_thread(self._store.finalize, claim, response, evidence=evidence,
                                          signature=streak[0], same_count=streak[1]):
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
        if self._lost:
            raise RuntimeError(_LOST)
        rows = await asyncio.to_thread(self._store.pending_reviews, context.project.id, context.workflow_id)
        return json.dumps(rows)

    async def submit_review(self, context: ProjectWorkflow, decision_id: str, submission_id: str,
                            context_digest: str, action: str) -> str:
        if self._lost:
            raise RuntimeError(_LOST)
        accepted = await asyncio.to_thread(
            self._store.submit_review, context.project.id, context.workflow_id, decision_id, context_digest,
            {"submission_id": submission_id, "action": action},
        )
        if not accepted:
            raise ValueError("review is unavailable")
        return json.dumps({"decision_id": decision_id, "status": "accepted"})
