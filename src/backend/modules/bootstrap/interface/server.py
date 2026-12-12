"""Supervisor MCP server. GĐ A: tool `ping`. GĐ B: tool `report_and_wait` (Verifier + luật cứng)."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Mount

from modules.access.interface.auth import BearerAuthMiddleware, ManagedPrincipal
from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.policy.domain.rules import DELEGATE_ACTIONS
from modules.legacy.runtime_owner import runtime_owner

# Direct script entry points start with src/backend on the import path.
_source_root = str(Path(__file__).resolve().parents[4])
if _source_root not in sys.path:
    sys.path.insert(0, _source_root)

from mcp_tool.tools import register_v1_tools, register_v2_tools

log = logging.getLogger("supervisor")

EXIT_OWNERSHIP_LOST = 70   # managed PostgreSQL ownership lost: restart the service to take the lock again
GRACEFUL_SHUTDOWN_SEC = 10  # uvicorn: open connections are cut after this long
EXIT_DEADLINE_SEC = 25      # watchdog from loss detection: cleanup (10 s) + graceful shutdown + margin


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

    register_v1_tools(mcp, engine)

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

    portal = register_v2_tools(
        v2_mcp,
        engine,
        managed_router,
        review_enabled=review_enabled,
        decision_scope=config.decision_scope,
        delegate_actions=DELEGATE_ACTIONS,
        stop_exists=lambda: engine._stop_exists(),
    )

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
        from modules.bootstrap.interface.management import build_management
        vault_keys = None
        if os.environ.get("SUPERVISOR_VAULT_KEYS", "").strip():
            from modules.access.infrastructure.credential_vault import Keyring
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
        from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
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
                from modules.access.infrastructure.credential_vault import Keyring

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
