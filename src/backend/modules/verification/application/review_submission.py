"""Publish GitHub pull requests after durable, project-scoped preflight."""
from __future__ import annotations

import asyncio
import logging

from modules.project.application.project_routing import ProjectWorkflow

log = logging.getLogger(__name__)


class ReviewSubmissions:
    def __init__(self, registry, preflight, integrations, *, database_errors):
        self._database_errors = database_errors
        self.registry = registry
        self.preflight = preflight
        self.integrations = {
            workflow: integration for workflow, integration in integrations.items()
            if getattr(integration, "allow_pr_submission", False)
        }
        self.closed = asyncio.Event()
        self.worker = None

    def start(self):
        if self.integrations:
            self.worker = asyncio.create_task(self._dispatch())

    async def drain(self):
        self.closed.set()
        if self.worker is not None:
            await self.worker

    def settings(self, context):
        if context.workflow_id not in self.integrations or self.closed.is_set():
            raise ValueError("review submission disabled")
        project = context.project.id
        policy = self.registry.get_release_policy(project)
        if policy is None:
            raise ValueError("configure release branches before submitting")
        return {**self.preflight.review_settings(context),
                "auto_merge": policy.auto_merge, "stop_active": self.registry.workflow_stopped(project, context.workflow_id),
                "review_branch": policy.review_branch, "main_branch": policy.main_branch,
                "review_branch_revision": policy.revision}

    async def submit(self, context, digest, request_id, branch, commit, task_id, manifest_revision):
        if context.workflow_id not in self.integrations or self.closed.is_set():
            raise ValueError("GitHub pull request submission is disabled for this workflow")
        target = await asyncio.to_thread(self.registry.get_review_branch, context.project.id)
        if target is None or target.name == branch:
            raise ValueError("Configure a separate review branch before submitting a pull request")
        task = await asyncio.to_thread(self.preflight.review_task, context, task_id, manifest_revision)
        policy = await asyncio.to_thread(self.registry.get_release_policy, context.project.id)
        if not policy or policy.review_branch != target.name or policy.main_branch == branch:
            raise ValueError("invalid review source or policy")
        release = {"mode": policy.mode, "main": policy.main_branch, "revision": policy.revision,
                   "automatic": policy.auto_merge, "verification_branch": context.project.git_branch}
        await self.preflight.submit(context, digest, request_id, branch, commit, review_request={
            **task, "release": release, "target": target.name, "target_revision": target.revision,
        })
        return await self.status(context, request_id)

    async def status(self, context, request_id):
        return await asyncio.to_thread(
            self.preflight.queue.submission_status, (context.project.id, context.workflow_id, request_id),
        )

    async def _dispatch(self):
        while not self.closed.is_set() and self.preflight.owned():
            try:
                item = await asyncio.to_thread(self.preflight.queue.pending_submission)
                if item is not None:
                    result = await asyncio.to_thread(self._publish, *item)
                    if not self.closed.is_set() and self.preflight.owned():
                        await asyncio.to_thread(self.preflight.queue.finish_submission, item[:3], result)
                    continue
            except self._database_errors:
                log.warning("review_submission_database_unavailable")
            try:
                await asyncio.wait_for(self.closed.wait(), timeout=0.5)
            except TimeoutError:
                pass

    def _publish(self, project_id, workflow_id, request_id, binding, preflight):
        if not preflight or preflight.get("status") != "pass":
            return {"status": "blocked", "reason": "preflight_did_not_pass"}
        integration = self.integrations.get(workflow_id)
        project = self.registry.get_workflow(project_id, workflow_id)
        if integration is None or project is None:
            return {"status": "blocked", "reason": "review_submission_unavailable"}
        context = ProjectWorkflow(project, workflow_id)

        def current():
            if self.closed.is_set():
                raise ValueError("review submission runtime is stopping")
            if self.registry.get_workflow(project_id, workflow_id) != project:
                raise ValueError("project configuration changed before review submission")
            target = self.registry.get_review_branch(project_id)
            if target is None or (target.name, target.revision) != (binding["target"], binding["target_revision"]):
                raise ValueError("review branch changed before review submission")
            evidence = self.preflight.review_evidence(
                context, request_id, binding["task_id"], binding["manifest_revision"],
            )
            if any(evidence[key] != binding[key] for key in ("task_revision", "manifest_digest", "criteria")):
                raise ValueError("manifest changed before review submission")
            return target, evidence

        try:
            target, evidence = current()

            def recheck():
                if current() != (target, evidence):
                    raise ValueError("preflight evidence changed before review submission")

            review = integration.submit(context, evidence, target, recheck)
            return {"status": "ready", "context": review}
        except ValueError as exc:
            return {"status": "blocked", "reason": str(exc)}
        except self._database_errors:
            raise
        except Exception:
            log.warning("review_submission_unavailable")
            return {"status": "blocked", "reason": "review_submission_unavailable"}
