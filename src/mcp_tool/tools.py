"""Register the managed Supervisor MCP tools with an existing transport."""

from __future__ import annotations

import json
from collections.abc import Collection
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP


def register_tools(mcp: FastMCP, managed_router, *, delegate_actions: Collection[str]) -> object | None:
    def require_role(ctx: Context, role: str, *, missing_principal: str = "not authorized for this tool"):
        request = ctx.request_context.request
        if request is None or getattr(request.state, "supervisor_role", None) != role:
            raise ValueError("not authorized for this tool")
        principal = getattr(request.state, "supervisor_managed_principal", None)
        if principal is None:
            raise ValueError(missing_principal)
        return principal

    @mcp.tool()
    async def report_and_wait(request_id: str, summary: str, commit: str, ctx: Context, workflow_id: UUID,
                              test_output: str = "", task_id: str | None = None,
                              manifest_revision: int | None = None) -> str:
        """Report a commit with a workflow-unique request ID. Reuse the ID only for identical payloads."""
        principal = require_role(ctx, "agent")
        return await managed_router.report_and_wait(
            principal, workflow_id, request_id, summary, commit, test_output,
            task_id=task_id, manifest_revision=manifest_revision,
        )

    @mcp.tool()
    async def get_report_status(request_id: str, ctx: Context, workflow_id: UUID) -> str:
        """Read the stored request state and current STOP flag without executing a report."""
        principal = require_role(ctx, "agent")
        return await managed_router.get_report_status(principal, workflow_id, request_id)

    if getattr(managed_router, "preflight", None) is not None:
        @mcp.tool()
        async def start_preflight(workflow_id: UUID, request_id: str, branch: str, commit: str, ctx: Context) -> str:
            """Queue build/test on a full commit SHA from an approved development branch."""
            principal = require_role(ctx, "agent", missing_principal="preflight requires a managed project agent")
            return json.dumps(await managed_router.start_preflight(principal, workflow_id, request_id, branch, commit))

        @mcp.tool()
        async def get_preflight_status(workflow_id: UUID, request_id: str, ctx: Context) -> str:
            """Read an existing build/test request without starting a new check."""
            principal = require_role(ctx, "agent", missing_principal="preflight requires a managed project agent")
            return json.dumps(await managed_router.get_preflight_status(principal, workflow_id, request_id))

    if getattr(managed_router, "review_submissions", None) is not None:
        @mcp.tool()
        async def get_review_settings(workflow_id: UUID, ctx: Context) -> str:
            """Read allowed branch prefixes, task IDs and revisions for the paired workflow."""
            principal = require_role(ctx, "agent", missing_principal="review requires a project agent")
            return json.dumps(await managed_router.get_review_settings(principal, workflow_id))

        @mcp.tool()
        async def submit_for_review(workflow_id: UUID, request_id: str, branch: str, commit: str,
                                    task_id: str, manifest_revision: int, ctx: Context) -> str:
            """Queue preflight and GitHub PR submission once for a pushed SHA and approved task."""
            principal = require_role(ctx, "agent", missing_principal="review submission requires a managed project agent")
            return json.dumps(await managed_router.submit_for_review(
                principal, workflow_id, request_id, branch, commit, task_id, manifest_revision,
            ))

        @mcp.tool()
        async def get_review_submission_status(workflow_id: UUID, request_id: str, ctx: Context) -> str:
            """Read preflight and pull request status without resubmitting the commit."""
            principal = require_role(ctx, "agent", missing_principal="review submission requires a managed project agent")
            return json.dumps(await managed_router.get_review_submission_status(principal, workflow_id, request_id))

    if getattr(managed_router, "github_reviews", None):
        @mcp.tool()
        async def get_github_review_context(workflow_id: UUID, pull_number: int, request_id: str,
                                            task_id: str, manifest_revision: int, ctx: Context) -> str:
            """Read the task, diff and current GitHub review for a verified pull request."""
            request = ctx.request_context.request
            principal = getattr(request.state, "supervisor_managed_principal", None) if request else None
            if principal is None:
                raise ValueError("GitHub review requires a managed project credential")
            result = await managed_router.get_github_review_context(
                principal, workflow_id, pull_number, request_id, task_id, manifest_revision,
            )
            return json.dumps(result)

    portal = getattr(managed_router, "portal", None)
    if portal is not None:
        @mcp.tool()
        async def prove_project_activation(workflow_id: UUID, ctx: Context) -> str:
            """Request a reviewer connectivity check for this project's approved verification."""
            principal = require_role(ctx, "agent", missing_principal="not authorized for portal activation")
            return await managed_router.prove_activation(principal, workflow_id)

    @mcp.tool()
    async def list_pending_decisions(ctx: Context, workflow_id: UUID) -> str:
        """Read pending review references in the configured workflow."""
        principal = require_role(ctx, "reviewer")
        return await managed_router.list_pending_decisions(principal, workflow_id)

    @mcp.tool()
    async def submit_review(decision_id: str, submission_id: str, context_digest: str, action: str,
                            ctx: Context, workflow_id: UUID) -> str:
        """Submit one advisory decision for a pending review reference."""
        principal = require_role(ctx, "reviewer", missing_principal="review is unavailable")
        if action not in delegate_actions:
            raise ValueError("action is not allowed by the delegation policy")
        return await managed_router.submit_review(
            principal, workflow_id, decision_id, submission_id, context_digest, action,
        )

    return portal
