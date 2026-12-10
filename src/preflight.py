"""Dispatch build/test checks using the existing managed verifier profiles."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
from dataclasses import asdict

import psycopg

from project_routing import ProjectWorkflow
from task_manifest import FULL_OID

log = logging.getLogger(__name__)
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")


def valid_branch(branch):
    return (_BRANCH.fullmatch(branch) is not None
            and ".." not in branch and not branch.endswith(".")
            and all(part and not part.startswith(".") and not part.endswith(".lock")
                    for part in branch.split("/")))


def profile_digest(verifier):
    values = (verifier.coverage_profile(), asdict(verifier.policy), verifier.tool_paths)
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


class Preflight:
    def __init__(self, queue, registry, resolve_execution, allowed_prefixes, owned):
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

    def _execution(self, context):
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

    def review_evidence(self, context, request_id, task_id, manifest_revision):
        self._enabled(context.workflow_id)
        execution = self._execution(context)
        manifest = execution.manifest
        if manifest is None or manifest.revision != manifest_revision:
            raise ValueError("review requires the current approved task manifest")
        task = next((task for task in manifest.tasks if task.task_id == task_id), None)
        if task is None:
            raise ValueError("task is outside the approved manifest")
        evidence = self.queue.review_status((context.project.id, context.workflow_id, request_id))
        if (not evidence or evidence["profile"] != profile_digest(execution.verifier)
                or not evidence["branch"].startswith(self.allowed_prefixes[context.workflow_id])
                or evidence["result"].get("status") != "pass"
                or evidence["result"].get("resolved_commit") != evidence["commit"]):
            raise ValueError("review requires a current matching preflight PASS")
        return {
            **evidence, "task_id": task.task_id, "task_revision": task.revision,
            "manifest_revision": manifest.revision, "manifest_digest": manifest.digest,
            "criteria": task.criteria,
        }

    async def submit(self, context, digest, request_id, branch, commit):
        self._enabled(context.workflow_id)
        if (not valid_branch(branch) or not branch.startswith(self.allowed_prefixes[context.workflow_id])
                or not FULL_OID.fullmatch(commit)):
            raise ValueError("preflight requires an allowed branch and full commit SHA")
        key = context.project.id, context.workflow_id, request_id
        existing = await asyncio.to_thread(self.queue.status, key)
        if existing["status"] != "unknown_request":
            if (existing["branch"], existing["commit"]) != (branch, commit):
                raise ValueError("preflight request ID already used for another input")
            return existing
        verifier = await asyncio.to_thread(self._verifier, context)
        self._enabled(context.workflow_id)
        return await asyncio.to_thread(self.queue.register, key, digest, branch, commit, profile_digest(verifier))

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
            except psycopg.Error:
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
            if profile_digest(verifier) != claim.profile:
                return {"status": "error", "code": "profile_changed"}
            if cancelled.is_set():
                return {"status": "error", "code": "preflight_cancelled"}
            result = verifier.for_preflight(claim.branch, cancelled=cancelled.is_set).verify(claim.commit)
            return {**result.diagnostic(), "resolved_commit": result.resolved_commit,
                    "duration_sec": result.duration_sec}
        except psycopg.Error:
            raise
        except Exception:
            log.warning("preflight_verifier_unavailable")
            return {"status": "error", "code": "verification_unavailable"}
