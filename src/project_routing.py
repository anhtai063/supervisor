"""Authorization boundary between MCP and managed workflow operations."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from typing import Protocol
from uuid import UUID

from auth import ManagedPrincipal
from project_registry import ProjectRegistration, ProjectRegistry


@dataclass(frozen=True, slots=True)
class ProjectWorkflow:
    project: ProjectRegistration
    workflow_id: UUID


class WorkflowOperations(Protocol):
    async def report_and_wait(self, context: ProjectWorkflow, request_id: str, summary: str,
                              commit: str, test_output: str, *, task_id: str | None,
                              manifest_revision: int | None) -> str: ...

    async def get_report_status(self, context: ProjectWorkflow, request_id: str) -> str: ...

    async def list_pending_decisions(self, context: ProjectWorkflow) -> str: ...

    async def submit_review(self, context: ProjectWorkflow, decision_id: str, submission_id: str,
                            context_digest: str, action: str) -> str: ...


class ProjectRouter:
    def __init__(self, registry: ProjectRegistry, operations: WorkflowOperations, portal=None, *,
                 preflight=None, github_reviews=None):
        self._registry = registry
        self._operations = operations
        self.portal = portal
        self.preflight = preflight
        self.github_reviews = github_reviews or {}
        self.review_submissions = None
        if preflight is not None and any(getattr(adapter, "allow_pr_submission", False)
                                         for adapter in self.github_reviews.values()):
            from review_submission import ReviewSubmissions

            self.review_submissions = ReviewSubmissions(registry, preflight, self.github_reviews)

    async def reconcile_startup(self) -> None:
        hook = getattr(self._operations, "reconcile_startup", None)
        if hook is not None:
            await hook()
        if self.preflight is not None:
            self.preflight.start()
        if self.review_submissions is not None:
            self.review_submissions.start()

    async def drain(self) -> None:
        hook = getattr(self._operations, "drain", None)
        try:
            if self.review_submissions is not None:
                await self.review_submissions.drain()
            if self.preflight is not None:
                await self.preflight.drain()
        finally:
            if hook is not None:
                await hook()

    def set_exit_handler(self, handler) -> None:
        hook = getattr(self._operations, "set_exit_handler", None)
        if hook is not None:
            hook(handler)

    def authenticate(self, token: bytes) -> ManagedPrincipal | None:
        return self._registry.authenticate(token)

    async def _resolve(self, principal: ManagedPrincipal, workflow_id: UUID, role: str) -> ProjectWorkflow:
        if principal.role != role:
            raise ValueError("workflow is unavailable")
        project = await asyncio.to_thread(self._registry.resolve_workflow, principal, workflow_id)
        if project is None:
            raise ValueError("workflow is unavailable")
        return ProjectWorkflow(project, workflow_id)

    async def report_and_wait(self, principal: ManagedPrincipal, workflow_id: UUID, request_id: str,
                              summary: str, commit: str, test_output: str, *, task_id: str | None,
                              manifest_revision: int | None) -> str:
        context = await self._resolve(principal, workflow_id, "agent")
        return await self._operations.report_and_wait(
            context, request_id, summary, commit, test_output,
            task_id=task_id, manifest_revision=manifest_revision,
        )

    async def get_report_status(self, principal: ManagedPrincipal, workflow_id: UUID, request_id: str) -> str:
        context = await self._resolve(principal, workflow_id, "agent")
        return await self._operations.get_report_status(context, request_id)

    async def start_preflight(self, principal, workflow_id, request_id, branch, commit):
        context = await self._resolve(principal, workflow_id, "agent")
        return await self.preflight.submit(context, principal.token_digest, request_id, branch, commit)

    async def get_preflight_status(self, principal, workflow_id, request_id):
        context = await self._resolve(principal, workflow_id, "agent")
        return await self.preflight.status(context, request_id)

    async def submit_for_review(self, principal, workflow_id, request_id, branch, commit, task_id, manifest_revision):
        context = await self._resolve(principal, workflow_id, "agent")
        return await self.review_submissions.submit(
            context, principal.token_digest, request_id, branch, commit, task_id, manifest_revision,
        )

    async def get_review_submission_status(self, principal, workflow_id, request_id):
        context = await self._resolve(principal, workflow_id, "agent")
        return await self.review_submissions.status(context, request_id)

    async def get_github_review_context(self, principal, workflow_id, number, request_id, task_id,
                                        manifest_revision):
        if principal.role not in ("agent", "reviewer"):
            raise ValueError("workflow is unavailable")
        context = await self._resolve(principal, workflow_id, principal.role)
        integration = self.github_reviews.get(workflow_id)
        if integration is None:
            raise ValueError("GitHub review is unavailable for this workflow")
        review_branch = await asyncio.to_thread(self._registry.get_review_branch, context.project.id)
        selection = (context, request_id, task_id, manifest_revision)
        evidence = await asyncio.to_thread(self.preflight.review_evidence, *selection)
        result = await asyncio.to_thread(integration.read, context, number, evidence, review_branch=review_branch)
        current = await self._resolve(principal, workflow_id, principal.role)
        if current != context or evidence != await asyncio.to_thread(self.preflight.review_evidence, *selection):
            raise ValueError("workflow or preflight changed during GitHub review lookup")
        if review_branch != await asyncio.to_thread(self._registry.get_review_branch, context.project.id):
            raise ValueError("review branch changed during GitHub review lookup")
        return result

    async def list_pending_decisions(self, principal: ManagedPrincipal, workflow_id: UUID) -> str:
        context = await self._resolve(principal, workflow_id, "reviewer")
        if self.portal is not None:
            # Check runtime ownership before attempting a separate portal proof lookup.
            existing = json.loads(await self._operations.list_pending_decisions(context))
            return json.dumps(existing + await asyncio.to_thread(self.portal.pending, context, principal))
        return await self._operations.list_pending_decisions(context)

    async def submit_review(self, principal: ManagedPrincipal, workflow_id: UUID, decision_id: str,
                            submission_id: str, context_digest: str, action: str) -> str:
        context = await self._resolve(principal, workflow_id, "reviewer")
        if self.portal is not None:
            await self._operations.list_pending_decisions(context)
            if await asyncio.to_thread(self.portal.submit, context, principal, decision_id, submission_id,
                                       context_digest, action):
                return json.dumps({"decision_id": decision_id, "status": "accepted"})
        return await self._operations.submit_review(context, decision_id, submission_id, context_digest, action)

    async def prove_activation(self, principal: ManagedPrincipal, workflow_id: UUID) -> str:
        context = await self._resolve(principal, workflow_id, "agent")
        if self.portal is None:
            raise ValueError("portal activation is unavailable")
        await self._operations.list_pending_decisions(context)
        return json.dumps(await asyncio.to_thread(self.portal.prove, context, principal))
