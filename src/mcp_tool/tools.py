"""Register the Supervisor MCP tools with an existing transport."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Collection
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP


MAX_SLEEP_SECONDS = 300  # khoảng hợp lệ của sleep_seconds: [0, 300]


def register_v1_tools(mcp: FastMCP, engine) -> None:
    @mcp.tool()
    async def ping(sleep_seconds: int = 0) -> str:
        """Kiểm tra đường ống MCP. Ngủ `sleep_seconds` giây (0..300) rồi trả "pong".

        Dùng sleep_seconds=90 để thử timeout của Codex Desktop.
        Ngoài khoảng [0, 300] thì trả lỗi, không tự cắt giá trị.
        """
        if not 0 <= sleep_seconds <= MAX_SLEEP_SECONDS:
            raise ValueError(
                f"sleep_seconds phải nằm trong [0, {MAX_SLEEP_SECONDS}], nhận được {sleep_seconds}"
            )
        if sleep_seconds:
            await asyncio.sleep(sleep_seconds)
        return "pong"

    @mcp.tool()
    async def report_and_wait(summary: str, commit: str, test_output: str = "") -> str:
        """Báo cáo xong một task và chờ chỉ thị tiếp theo.

        Supervisor tự build/test commit rồi trả JSON {verdict, assessment, next_instruction}.
        Nếu bị kẹt, gửi summary bắt đầu bằng "BLOCKED:" kèm lý do để đóng phiên ngay.
        Báo cáo bị kẹt trả thêm rule và source. File STOP luôn được ưu tiên.
        verdict: "continue" (làm theo next_instruction), "done" hoặc "blocked" (dừng).
        test_output chỉ để tham khảo, không được tin.
        """
        return await engine.report_and_wait(summary, commit, test_output)


def register_v2_tools(
    v2_mcp: FastMCP,
    engine,
    managed_router,
    *,
    review_enabled: bool,
    decision_scope: str,
    delegate_actions: Collection[str],
    stop_exists: Callable[[], bool],
) -> object | None:
    def require_role(ctx: Context, role: str):
        request = ctx.request_context.request
        if request is None or getattr(request.state, "supervisor_role", None) != role:
            raise ValueError("not authorized for this tool")
        return getattr(request.state, "supervisor_managed_principal", None)

    def managed_workflow(workflow_id: int | UUID | None) -> UUID:
        if not isinstance(workflow_id, UUID):
            raise ValueError("managed calls require a workflow UUID")
        return workflow_id

    @v2_mcp.tool()
    async def report_and_wait(request_id: str, summary: str, commit: str, ctx: Context, test_output: str = "",
                              task_id: str | None = None, manifest_revision: int | None = None,
                              workflow_id: int | UUID | None = None) -> str:
        """Report a commit with a workflow-unique request ID. Reuse the ID only for identical payloads."""
        principal = require_role(ctx, "agent")
        if principal is not None and managed_router is not None:
            return await managed_router.report_and_wait(
                principal, managed_workflow(workflow_id), request_id, summary, commit, test_output,
                task_id=task_id, manifest_revision=manifest_revision,
            )
        if workflow_id not in (None, 1):
            raise ValueError("not authorized for this workflow")
        return await engine.report_and_wait_v2(
            request_id, summary, commit, test_output, task_id=task_id, manifest_revision=manifest_revision,
        )

    @v2_mcp.tool()
    async def get_report_status(request_id: str, ctx: Context, workflow_id: int | UUID = 1) -> str:
        """Read the stored request state and current STOP flag without executing a report."""
        principal = require_role(ctx, "agent")
        if principal is not None and managed_router is not None:
            return await managed_router.get_report_status(principal, managed_workflow(workflow_id), request_id)
        return await engine.get_report_status(request_id, workflow_id)

    if getattr(managed_router, "preflight", None) is not None:
        @v2_mcp.tool()
        async def start_preflight(workflow_id: UUID, request_id: str, branch: str, commit: str, ctx: Context) -> str:
            """Queue build/test on a full commit SHA from an approved development branch."""
            principal = require_role(ctx, "agent")
            if principal is None:
                raise ValueError("preflight requires a managed project agent")
            return json.dumps(await managed_router.start_preflight(principal, workflow_id, request_id, branch, commit))

        @v2_mcp.tool()
        async def get_preflight_status(workflow_id: UUID, request_id: str, ctx: Context) -> str:
            """Read an existing build/test request without starting a new check."""
            principal = require_role(ctx, "agent")
            if principal is None:
                raise ValueError("preflight requires a managed project agent")
            return json.dumps(await managed_router.get_preflight_status(principal, workflow_id, request_id))

    if getattr(managed_router, "github_reviews", None):
        @v2_mcp.tool()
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
        @v2_mcp.tool()
        async def prove_project_activation(workflow_id: UUID, ctx: Context) -> str:
            """Request a reviewer connectivity check for this project's approved verification."""
            principal = require_role(ctx, "agent")
            if principal is None:
                raise ValueError("not authorized for portal activation")
            return await managed_router.prove_activation(principal, workflow_id)

    if review_enabled or managed_router is not None:
        @v2_mcp.tool()
        async def list_pending_decisions(ctx: Context, workflow_id: int | UUID = 1) -> str:
            """Read pending review references in the configured workflow."""
            principal = require_role(ctx, "reviewer")
            if principal is not None and managed_router is not None:
                return await managed_router.list_pending_decisions(principal, managed_workflow(workflow_id))
            pending = await asyncio.to_thread(
                engine.storage.pending_decisions, 1, decision_scope,
            ) if workflow_id == 1 else []
            for item in pending:
                item["context"] = json.loads(item.pop("context_json"))
            return json.dumps(pending)

        @v2_mcp.tool()
        async def submit_review(decision_id: str, submission_id: str, context_digest: str,
                                action: str,
                                ctx: Context, workflow_id: int | UUID = 1) -> str:
            """Submit one advisory decision for a pending review reference."""
            principal = require_role(ctx, "reviewer")
            if principal is None and (workflow_id != 1 or stop_exists()):
                raise ValueError("review is unavailable")
            if action not in delegate_actions:
                raise ValueError("action is not allowed by the delegation policy")
            if principal is not None and managed_router is not None:
                return await managed_router.submit_review(
                    principal, managed_workflow(workflow_id), decision_id, submission_id, context_digest, action,
                )
            await asyncio.to_thread(
                engine.storage.submit_decision, 1, decision_id, "external_mcp", submission_id, action,
                scope=decision_scope, context_digest=context_digest,
            )
            return json.dumps({"decision_id": decision_id, "status": "accepted"})

    return portal
