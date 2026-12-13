"""Coordinate managed MCP operations across backend modules."""
from __future__ import annotations

import asyncio
import json
from typing import Protocol
from uuid import UUID

from modules.access.domain.identity import ManagedPrincipal
from modules.project.application.project_routing import ProjectDirectory, ProjectScope, ProjectWorkflow


class WorkflowOperations(Protocol):
    async def report_and_wait(self, context: ProjectWorkflow, request_id: str, summary: str,
                              commit: str, test_output: str, *, task_id: str | None,
                              manifest_revision: int | None) -> dict: ...

    async def get_report_status(self, context: ProjectWorkflow, request_id: str) -> dict: ...

    async def list_pending_decisions(self, context: ProjectWorkflow) -> list[dict]: ...

    async def submit_review(self, context: ProjectWorkflow, decision_id: str, submission_id: str,
                            context_digest: str, action: str) -> dict: ...


class ProjectRouter:
    def __init__(self, registry: ProjectDirectory, operations: WorkflowOperations, portal=None, *,
                 preflight=None, github_reviews=None, review_submissions=None):
        self._scope = ProjectScope(registry)
        self._operations = operations
        self.portal = portal
        self.preflight = preflight
        self.github_reviews = github_reviews or {}
        self.review_submissions = review_submissions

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
            try:
                if self.review_submissions is not None:
                    await self.review_submissions.drain()
            finally:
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
        return self._scope.authenticate(token)

    async def report_and_wait(self, principal: ManagedPrincipal, workflow_id: UUID, request_id: str,
                              summary: str, commit: str, test_output: str, *, task_id: str | None,
                              manifest_revision: int | None) -> str:
        context = await self._scope.resolve(principal, workflow_id, "agent")
        response = await self._operations.report_and_wait(
            context, request_id, summary, commit, test_output,
            task_id=task_id, manifest_revision=manifest_revision,
        )
        return json.dumps(response)

    async def get_report_status(self, principal: ManagedPrincipal, workflow_id: UUID, request_id: str) -> str:
        context = await self._scope.resolve(principal, workflow_id, "agent")
        return json.dumps(await self._operations.get_report_status(context, request_id))

    async def start_preflight(self, principal, workflow_id, request_id, branch, commit):
        context = await self._scope.resolve(principal, workflow_id, "agent")
        return await self.preflight.submit(context, principal.token_digest, request_id, branch, commit)

    async def get_preflight_status(self, principal, workflow_id, request_id):
        context = await self._scope.resolve(principal, workflow_id, "agent")
        return await self.preflight.status(context, request_id)

    async def get_review_settings(self, principal, workflow_id):
        context = await self._scope.resolve(principal, workflow_id, "agent")
        return await asyncio.to_thread(self.review_submissions.settings, context)

    async def submit_for_review(self, principal, workflow_id, request_id, branch, commit, task_id, manifest_revision):
        context = await self._scope.resolve(principal, workflow_id, "agent")
        return await self.review_submissions.submit(
            context, principal.token_digest, request_id, branch, commit, task_id, manifest_revision,
        )

    async def get_review_submission_status(self, principal, workflow_id, request_id):
        context = await self._scope.resolve(principal, workflow_id, "agent")
        return await self.review_submissions.status(context, request_id)

    async def get_github_review_context(self, principal, workflow_id, number, request_id, task_id,
                                        manifest_revision):
        if principal.role not in ("agent", "reviewer"):
            raise ValueError("workflow is unavailable")
        context = await self._scope.resolve(principal, workflow_id, principal.role)
        integration = self.github_reviews.get(workflow_id)
        if integration is None:
            raise ValueError("GitHub review is unavailable for this workflow")
        review_branch = await self._scope.get_review_branch(context.project.id)
        selection = (context, request_id, task_id, manifest_revision)
        evidence = await asyncio.to_thread(self.preflight.review_evidence, *selection)
        result = await asyncio.to_thread(integration.read, context, number, evidence, review_branch=review_branch)
        current = await self._scope.resolve(principal, workflow_id, principal.role)
        if current != context or evidence != await asyncio.to_thread(self.preflight.review_evidence, *selection):
            raise ValueError("workflow or preflight changed during GitHub review lookup")
        if review_branch != await self._scope.get_review_branch(context.project.id):
            raise ValueError("review branch changed during GitHub review lookup")
        return result

    async def list_pending_decisions(self, principal: ManagedPrincipal, workflow_id: UUID) -> str:
        context = await self._scope.resolve(principal, workflow_id, "reviewer")
        # Check runtime ownership before attempting a separate portal proof lookup.
        decisions = await self._operations.list_pending_decisions(context)
        if self.portal is not None:
            decisions = decisions + await asyncio.to_thread(self.portal.pending, context, principal)
        return json.dumps(decisions)

    async def submit_review(self, principal: ManagedPrincipal, workflow_id: UUID, decision_id: str,
                            submission_id: str, context_digest: str, action: str) -> str:
        context = await self._scope.resolve(principal, workflow_id, "reviewer")
        if self.portal is not None:
            await self._operations.list_pending_decisions(context)
            if await asyncio.to_thread(self.portal.submit, context, principal, decision_id, submission_id,
                                       context_digest, action):
                return json.dumps({"decision_id": decision_id, "status": "accepted"})
        response = await self._operations.submit_review(context, decision_id, submission_id, context_digest, action)
        return json.dumps(response)

    async def prove_activation(self, principal: ManagedPrincipal, workflow_id: UUID) -> str:
        context = await self._scope.resolve(principal, workflow_id, "agent")
        if self.portal is None:
            raise ValueError("portal activation is unavailable")
        await self._operations.list_pending_decisions(context)
        return json.dumps(await asyncio.to_thread(self.portal.prove, context, principal))
