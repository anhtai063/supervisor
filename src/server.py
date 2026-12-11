"""Supervisor MCP server. GĐ A: tool `ping`. GĐ B: tool `report_and_wait` (Verifier + luật cứng)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
from contextlib import asynccontextmanager
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

import uvicorn
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Mount

from auth import BearerAuthMiddleware, ManagedPrincipal
from config import Config
from engine import Engine
from rules import DELEGATE_ACTIONS
from runtime_owner import runtime_owner

log = logging.getLogger("supervisor")

EXIT_OWNERSHIP_LOST = 70   # managed PostgreSQL ownership lost: restart the service to take the lock again
GRACEFUL_SHUTDOWN_SEC = 10  # uvicorn: open connections are cut after this long
EXIT_DEADLINE_SEC = 25      # watchdog from loss detection: cleanup (10 s) + graceful shutdown + margin
MAX_SLEEP_SECONDS = 300  # khoảng hợp lệ của sleep_seconds: [0, 300]


class ManagedRouter(Protocol):
    """Operations authorize the principal and workflow before accessing project data."""

    def authenticate(self, token: bytes) -> ManagedPrincipal | None: ...

    async def report_and_wait(
        self, principal: ManagedPrincipal, workflow_id: UUID, request_id: str,
        summary: str, commit: str, test_output: str, *,
        task_id: str | None, manifest_revision: int | None,
    ) -> str: ...

    async def get_report_status(
        self, principal: ManagedPrincipal, workflow_id: UUID, request_id: str,
    ) -> str: ...

    async def list_pending_decisions(self, principal: ManagedPrincipal, workflow_id: UUID) -> str: ...

    async def submit_review(
        self, principal: ManagedPrincipal, workflow_id: UUID, decision_id: str,
        submission_id: str, context_digest: str, action: str,
    ) -> str: ...


def mcp_transport_security(config: Config) -> TransportSecuritySettings | None:
    origin = os.environ.get("SUPERVISOR_MCP_HTTPS_ORIGIN", "").strip()
    if not origin:
        return None
    public = urlsplit(origin)
    if (public.scheme != "https" or not public.hostname or public.username or public.password
            or origin != f"https://{public.netloc}" or "*" in public.netloc or public.port not in (None, 443)):
        raise ValueError("invalid MCP HTTPS origin")
    address = f"[{config.host}]" if ":" in config.host else config.host
    direct = f"{address}:{config.port}"
    return TransportSecuritySettings(allowed_hosts=[public.netloc, direct],
                                     allowed_origins=[origin, f"http://{direct}"])


def build_mcp(config: Config, engine: Engine | None = None) -> FastMCP:
    mcp = FastMCP("supervisor", host=config.host, port=config.port,
                  transport_security=mcp_transport_security(config))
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


def build_app(config: Config, *, managed_router: ManagedRouter | None = None):
    """Authenticated MCP v1 at /mcp and v2 at /v2/mcp."""
    engine = Engine(config)
    legacy = build_mcp(config, engine).streamable_http_app()
    review_enabled = config.decision_mode == "external_mcp" and bool(
        config.decision_review_token and config.decision_scope
    )
    # A session ID must never expose another principal's response stream.
    v2_mcp = FastMCP(
        "supervisor-v2", host=config.host, port=config.port,
        stateless_http=review_enabled or managed_router is not None,
        transport_security=mcp_transport_security(config),
    )

    def require_role(ctx: Context, role: str) -> ManagedPrincipal | None:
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

    if getattr(managed_router, "review_submissions", None) is not None:
        @v2_mcp.tool()
        async def submit_for_review(workflow_id: UUID, request_id: str, branch: str, commit: str,
                                    task_id: str, manifest_revision: int, ctx: Context) -> str:
            """Queue preflight and GitHub PR submission once for a pushed SHA and approved task."""
            principal = require_role(ctx, "agent")
            if principal is None:
                raise ValueError("review submission requires a managed project agent")
            result = await managed_router.submit_for_review(
                principal, workflow_id, request_id, branch, commit, task_id, manifest_revision,
            )
            return json.dumps(result)

        @v2_mcp.tool()
        async def get_review_submission_status(workflow_id: UUID, request_id: str, ctx: Context) -> str:
            """Read preflight, pull request and marker for an existing submission without resubmitting its SHA."""
            principal = require_role(ctx, "agent")
            if principal is None:
                raise ValueError("review submission requires a managed project agent")
            return json.dumps(await managed_router.get_review_submission_status(principal, workflow_id, request_id))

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
                engine.storage.pending_decisions, 1, config.decision_scope,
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
            if principal is None and (workflow_id != 1 or engine._stop_exists()):
                raise ValueError("review is unavailable")
            if action not in DELEGATE_ACTIONS:
                raise ValueError("action is not allowed by the delegation policy")
            if principal is not None and managed_router is not None:
                return await managed_router.submit_review(
                    principal, managed_workflow(workflow_id), decision_id, submission_id, context_digest, action,
                )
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
            if managed_router is not None:
                hook = getattr(managed_router, "reconcile_startup", None)
                if hook is not None:
                    await hook()
            try:
                async with legacy.router.lifespan_context(legacy), v2.router.lifespan_context(v2):
                    yield
            finally:
                try:
                    await engine.drain()
                finally:
                    if managed_router is not None:
                        hook = getattr(managed_router, "drain", None)
                        if hook is not None:
                            await hook()

    app = Starlette(routes=[Mount("/v2", app=v2), Mount("", app=legacy)], lifespan=lifespan)
    protected = BearerAuthMiddleware(
        app, config.token, review_token=config.decision_review_token if review_enabled else "",
        authenticate_managed=managed_router.authenticate if managed_router is not None else None,
    )

    admin_secret = os.environ.get("SUPERVISOR_ADMIN_SECRET", "")
    if admin_secret:
        from management import build_management
        vault_keys = None
        if os.environ.get("SUPERVISOR_VAULT_KEYS", "").strip():
            from credential_vault import Keyring
            vault_keys = Keyring.from_env()  # an invalid key ring stops startup instead of disabling the vault
        management = build_management(os.environ["SUPERVISOR_POSTGRES_DSN"], admin_secret,
                                      os.environ["SUPERVISOR_ADMIN_ORIGIN"],
                                      os.environ.get("SUPERVISOR_ADMIN_STATIC_DIR"),
                                      os.environ.get("SUPERVISOR_VIEWER_SECRET"),
                                      os.environ.get("SUPERVISOR_MANAGEMENT_SECRET_LOGIN", "on").strip().lower() != "off",
                                      vault_keys=vault_keys, portal=portal)
        async def dispatch(scope, receive, send):
            path = scope.get("path", "")
            target = management if scope["type"] == "http" and (path.startswith("/api/admin/") or path == "/admin" or path.startswith("/admin/")) else protected
            await target(scope, receive, send)
        return dispatch
    return protected


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # The standard HTTP client INFO message includes the configured gateway URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = Config.from_env()
    config.validate_for_verifier()
    log.info("Supervisor MCP nghe tại %s:%s (endpoint /mcp)", config.host, config.port)
    dsn = os.environ.get("SUPERVISOR_POSTGRES_DSN", "").strip()
    profiles = os.environ.get("SUPERVISOR_MANAGED_PROFILES", "").strip()
    portal_enabled = os.environ.get("SUPERVISOR_PORTAL_ACTIVATION", "").strip().lower() == "on"
    if bool(dsn) != bool(profiles or portal_enabled):
        raise RuntimeError("managed runtime requires a PostgreSQL DSN and profiles or portal activation")
    router = None
    if dsn:
        from managed_runtime import build_managed_router
        if portal_enabled:
            root = os.environ.get("SUPERVISOR_SETUP_ROOT", "").strip()
            if not root or not os.environ.get("SUPERVISOR_ADMIN_SECRET", "").strip():
                raise RuntimeError("portal activation requires a setup root and management listener")
            models = tuple(model.strip() for model in os.environ.get("SUPERVISOR_PORTAL_REVIEWER_MODELS", "strong").split(",")
                           if model.strip())
            if not models:
                raise RuntimeError("portal activation requires an approved reviewer model")
            keys = None
            if os.environ.get("SUPERVISOR_VAULT_KEYS", "").strip():
                from credential_vault import Keyring

                keys = Keyring.from_env()
            router = build_managed_router(dsn, profiles, portal_root=root,
                                          tool_cache=os.environ.get("SUPERVISOR_TOOL_CACHE"),
                                          reviewer_models=models, vault_keys=keys)
        else:
            router = build_managed_router(dsn, profiles)
    sys.exit(serve(config, router))


def serve(config: Config, router: ManagedRouter | None) -> int:
    """Run the shared listener; return the process exit code.

    On confirmed managed ownership loss (D2-c) the runtime has already stopped accepting work and
    cancelled in-flight verification and review. The host then stops the one shared listener (legacy MCP,
    managed MCP and Web Admin) with a bounded graceful period, and a watchdog ends the process with
    EXIT_OWNERSHIP_LOST even if shutdown hangs. Restart policy belongs to the service manager.
    """
    server = uvicorn.Server(uvicorn.Config(
        build_app(config, managed_router=router),
        host=config.host,
        port=config.port,
        timeout_keep_alive=650,  # giữ kết nối cho tool chạy lâu
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SEC,
        log_level="info",
    ))
    lost = threading.Event()

    def on_ownership_lost() -> None:
        if lost.is_set():
            return
        lost.set()
        watchdog = threading.Timer(EXIT_DEADLINE_SEC, os._exit, (EXIT_OWNERSHIP_LOST,))
        watchdog.daemon = True
        watchdog.start()
        server.should_exit = True

    if router is not None:
        hook = getattr(router, "set_exit_handler", None)
        if hook is not None:
            hook(on_ownership_lost)
    server.run()
    return EXIT_OWNERSHIP_LOST if lost.is_set() else 0


if __name__ == "__main__":
    main()
