"""Supervisor MCP server. GĐ A: tool `ping`. GĐ B: tool `report_and_wait` (Verifier + luật cứng)."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from starlette.applications import Starlette
from starlette.routing import Mount

from auth import BearerAuthMiddleware
from config import Config
from engine import Engine
from rules import DELEGATE_ACTIONS
from runtime_owner import runtime_owner

log = logging.getLogger("supervisor")

MAX_SLEEP_SECONDS = 300  # khoảng hợp lệ của sleep_seconds: [0, 300]


def build_mcp(config: Config, engine: Engine | None = None) -> FastMCP:
    mcp = FastMCP("supervisor", host=config.host, port=config.port)
    engine = engine or Engine(config)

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

    return mcp


def build_app(config: Config):
    """Authenticated MCP v1 at /mcp and v2 at /v2/mcp."""
    engine = Engine(config)
    legacy = build_mcp(config, engine).streamable_http_app()
    review_enabled = config.decision_mode == "external_mcp" and bool(
        config.decision_review_token and config.decision_scope
    )
    # Sharing a session ID across principals must never expose a caller's
    # response stream to the other role.
    v2_mcp = FastMCP("supervisor-v2", host=config.host, port=config.port, stateless_http=review_enabled)

    def require_role(ctx: Context, role: str) -> None:
        request = ctx.request_context.request
        if request is None or getattr(request.state, "supervisor_role", None) != role:
            raise ValueError("not authorized for this tool")

    @v2_mcp.tool()
    async def report_and_wait(request_id: str, summary: str, commit: str, ctx: Context, test_output: str = "",
                              task_id: str | None = None, manifest_revision: int | None = None) -> str:
        """Report a commit with a workflow-unique request ID. Reuse the ID only for identical payloads."""
        require_role(ctx, "agent")
        return await engine.report_and_wait_v2(
            request_id, summary, commit, test_output, task_id=task_id, manifest_revision=manifest_revision,
        )

    @v2_mcp.tool()
    async def get_report_status(request_id: str, ctx: Context, workflow_id: int = 1) -> str:
        """Read the stored request state and current STOP flag without executing a report."""
        require_role(ctx, "agent")
        return await engine.get_report_status(request_id, workflow_id)

    if review_enabled:
        @v2_mcp.tool()
        async def list_pending_decisions(ctx: Context, workflow_id: int = 1) -> str:
            """Read pending review references in the configured workflow."""
            require_role(ctx, "reviewer")
            pending = await asyncio.to_thread(
                engine.storage.pending_decisions, 1, config.decision_scope,
            ) if workflow_id == 1 else []
            for item in pending:
                item["context"] = json.loads(item.pop("context_json"))
            return json.dumps(pending)

        @v2_mcp.tool()
        async def submit_review(decision_id: str, submission_id: str, context_digest: str,
                                action: str,
                                ctx: Context, workflow_id: int = 1) -> str:
            """Submit one advisory decision for a pending review reference."""
            require_role(ctx, "reviewer")
            if workflow_id != 1 or engine._stop_exists():
                raise ValueError("review is unavailable")
            if action not in DELEGATE_ACTIONS:
                raise ValueError("action is not allowed by the delegation policy")
            await asyncio.to_thread(
                engine.storage.submit_decision, 1, decision_id, "external_mcp", submission_id, action,
                scope=config.decision_scope, context_digest=context_digest,
            )
            return json.dumps({"decision_id": decision_id, "status": "accepted"})

    v2 = v2_mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        with runtime_owner(engine.storage.path.parent):
            # No authorization is inferred from the presence of a queued
            # request. A new authenticated call can claim never-started work.
            await asyncio.to_thread(engine.storage.reconcile_startup)
            await asyncio.to_thread(engine.flush_notifications)
            try:
                async with legacy.router.lifespan_context(legacy), v2.router.lifespan_context(v2):
                    yield
            finally:
                await engine.drain()

    app = Starlette(routes=[Mount("/v2", app=v2), Mount("", app=legacy)], lifespan=lifespan)
    return BearerAuthMiddleware(app, config.token, review_token=config.decision_review_token if review_enabled else "")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # The standard HTTP client INFO message includes the configured gateway URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = Config.from_env()
    config.validate_for_verifier()
    log.info("Supervisor MCP nghe tại %s:%s (endpoint /mcp)", config.host, config.port)
    uvicorn.run(
        build_app(config),
        host=config.host,
        port=config.port,
        timeout_keep_alive=650,  # giữ kết nối cho tool chạy lâu
        log_level="info",
    )


if __name__ == "__main__":
    main()
