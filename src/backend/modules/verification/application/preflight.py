"""Dispatch build/test checks using the existing managed verifier profiles."""
from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Protocol

from modules.platform.git_branch import valid_branch
from modules.project.application.project_routing import ProjectWorkflow
from modules.policy.domain.task_manifest import FULL_OID, TaskManifest
from modules.verification.application.verifier import Verifier

log = logging.getLogger(__name__)


class PreflightExecution(Protocol):
    @property
    def verifier(self) -> Verifier: ...

    @property
    def manifest(self) -> TaskManifest | None: ...


class Preflight:
    def __init__(self, queue, registry, resolve_execution: Callable[[ProjectWorkflow], PreflightExecution | None],
                 allowed_prefixes, owned, *, database_error):
        self._database_error = database_error
        self.queue = queue
        self.registry = registry
        self.resolve_execution = resolve_execution
        self.allowed_prefixes = dict(allowed_prefixes)
        self.owned = owned
        self.closed = asyncio.Event()
        self.workers = []

    def start(self):
        self.workers = [asyncio.create_task(self._dispatch()) for _ in range(self.queue.parallel)]

    async def drain(self):
        self.closed.set()
        await asyncio.gather(*self.workers)

    def _enabled(self, workflow):
        if self.closed.is_set() or not self.owned() or workflow not in self.allowed_prefixes:
            raise ValueError("preflight is unavailable for this workflow")

    def _execution(self, context: ProjectWorkflow) -> PreflightExecution:
        execution = self.resolve_execution(context)
        if execution is None:
            raise ValueError("workflow verification profile is unavailable")
        verifier = execution.verifier
        policy = verifier.policy
        if (verifier.expected_remote != context.project.git_remote or policy is None
                or not policy.export_tree or not policy.scope_filesystem or not policy.require_namespaces):
            raise ValueError("preflight requires an isolated repository verifier")
        return execution

    def _verifier(self, context):
        return self._execution(context).verifier

    @staticmethod
    def _review_task(manifest, task_id, manifest_revision):
        if manifest is None or manifest.revision != manifest_revision:
            raise ValueError("review requires the current approved task manifest")
        task = next((task for task in manifest.tasks if task.task_id == task_id), None)
        if task is None:
            raise ValueError("task is outside the approved manifest")
        return {
            "task_id": task.task_id, "task_revision": task.revision,
            "manifest_revision": manifest.revision, "manifest_digest": manifest.digest,
            "criteria": task.criteria,
        }

    def review_settings(self, context):
        self._enabled(context.workflow_id)
        manifest = self._execution(context).manifest
        if manifest is None:
            raise ValueError("review requires an approved manifest")
        return {"allowed_prefixes": [self.allowed_prefixes[context.workflow_id]],
                "manifest_revision": manifest.revision, "task_ids": [t.task_id for t in manifest.tasks]}

    def review_task(self, context, task_id, manifest_revision):
        self._enabled(context.workflow_id)
        return self._review_task(self._execution(context).manifest, task_id, manifest_revision)

    def review_evidence(self, context, request_id, task_id, manifest_revision):
        self._enabled(context.workflow_id)
        return self.validate_evidence(context, request_id, task_id, manifest_revision)

    def validate_evidence(self, context, request_id, task_id, manifest_revision):
        # The merge process is independently elected and never starts the MCP runtime.
        execution = self._execution(context)
        task = self._review_task(execution.manifest, task_id, manifest_revision)
        evidence = self.queue.review_status((context.project.id, context.workflow_id, request_id))
        if (not evidence or evidence["profile"] != execution.verifier.execution_policy_fingerprint()
                or not evidence["branch"].startswith(self.allowed_prefixes[context.workflow_id])
                or evidence["result"].get("status") != "pass"
                or evidence["result"].get("resolved_commit") != evidence["commit"]):
            raise ValueError("review requires a current matching preflight PASS")
        if "release" in evidence:
            policy = self.registry.get_release_policy(context.project.id)
            if policy is None or evidence["release"] != {
                "mode": policy.mode, "main": policy.main_branch, "revision": policy.revision,
                "automatic": policy.auto_merge, "verification_branch": context.project.git_branch,
            }:
                raise ValueError("release policy changed")
            if policy.auto_merge:
                execution.verifier.coverage_snapshot(execution.manifest, evidence["commit"])
        return {**evidence, **task}

    async def submit(self, context, digest, request_id, branch, commit, *, review_request=None):
        self._enabled(context.workflow_id)
        if (not valid_branch(branch) or not branch.startswith(self.allowed_prefixes[context.workflow_id])
                or not FULL_OID.fullmatch(commit)):
            raise ValueError("preflight requires an allowed branch and full commit SHA")
        key = context.project.id, context.workflow_id, request_id
        existing = await asyncio.to_thread(self.queue.status, key)
        if existing["status"] != "unknown_request" and review_request is None:
            if (existing["branch"], existing["commit"]) != (branch, commit):
                raise ValueError("preflight request ID already used for another input")
            return existing
        verifier = await asyncio.to_thread(self._verifier, context)
        self._enabled(context.workflow_id)
        return await asyncio.to_thread(
            self.queue.register, key, digest, branch, commit, verifier.execution_policy_fingerprint(),
            review_request=review_request,
        )

    async def status(self, context, request_id):
        self._enabled(context.workflow_id)
        return await asyncio.to_thread(self.queue.status, (context.project.id, context.workflow_id, request_id))

    async def _dispatch(self):
        while not self.closed.is_set() and self.owned():
            try:
                claim = await asyncio.to_thread(self.queue.claim)
                if claim is not None:
                    await self._run(claim)
                    continue
            except self._database_error:
                log.warning("preflight_queue_database_unavailable")
            try:
                await asyncio.wait_for(self.closed.wait(), timeout=0.5)
            except TimeoutError:
                pass

    async def _run(self, claim):
        cancelled = threading.Event()
        if self.closed.is_set() or not self.owned():
            return
        job = asyncio.create_task(asyncio.to_thread(self._verify, claim, cancelled))
        try:
            while not job.done():
                done, _ = await asyncio.wait((job,), timeout=self.queue.lease / 4)
                if not done and (self.closed.is_set() or not self.owned()
                                 or not await asyncio.to_thread(self.queue.renew, claim)):
                    cancelled.set()
                    return
            if not self.closed.is_set() and self.owned():
                await asyncio.to_thread(self.queue.finish, claim, job.result())
        finally:
            cancelled.set()
            await job

    def _verify(self, claim, cancelled):
        try:
            project = self.registry.get_workflow(claim.project, claim.workflow)
            prefix = self.allowed_prefixes.get(claim.workflow)
            if project is None or not prefix or not valid_branch(claim.branch) or not claim.branch.startswith(prefix):
                return {"status": "error", "code": "branch_or_workflow_unavailable"}
            verifier = self._verifier(ProjectWorkflow(project, claim.workflow))
            if verifier.execution_policy_fingerprint() != claim.profile:
                return {"status": "error", "code": "profile_changed"}
            if cancelled.is_set():
                return {"status": "error", "code": "preflight_cancelled"}
            result = verifier.for_preflight(claim.branch, cancelled=cancelled.is_set).verify(claim.commit)
            return {**result.diagnostic(), "resolved_commit": result.resolved_commit,
                    "duration_sec": result.duration_sec}
        except self._database_error:
            raise
        except Exception:
            log.warning("preflight_verifier_unavailable")
            return {"status": "error", "code": "verification_unavailable"}
