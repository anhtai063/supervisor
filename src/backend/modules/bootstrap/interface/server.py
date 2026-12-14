"""PostgreSQL-backed Supervisor MCP and management listener."""
from __future__ import annotations

import logging
import os
import sys
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

import uvicorn
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Mount

from modules.bootstrap.infrastructure.vault_config import load_vault_keys
from modules.access.domain.identity import ManagedPrincipal
from modules.access.interface.auth import BearerAuthMiddleware
from modules.policy.domain.rules import DELEGATE_ACTIONS

# Direct script entry points start with src/backend on the import path.
_source_root = str(Path(__file__).resolve().parents[4])
if _source_root not in sys.path:
    sys.path.insert(0, _source_root)

from mcp_tool.tools import register_tools

log = logging.getLogger("supervisor")

EXIT_OWNERSHIP_LOST = 70   # managed PostgreSQL ownership lost: restart the service to take the lock again
GRACEFUL_SHUTDOWN_SEC = 10  # uvicorn: open connections are cut after this long
EXIT_DEADLINE_SEC = 25      # watchdog from loss detection: cleanup (10 s) + graceful shutdown + margin


@dataclass(frozen=True)
class Config:
    host: str
    port: int

    @classmethod
    def from_env(cls):
        load_dotenv(".env")
        port = int(os.environ.get("SUPERVISOR_PORT", "").strip() or "8765")
        if not 1 <= port <= 65535:
            raise ValueError("invalid SUPERVISOR_PORT")
        return cls(os.environ.get("SUPERVISOR_HOST", "0.0.0.0"), port)


class ManagedRouter(Protocol):
    """Operations authorize the principal and workflow before accessing project data."""

    async def reconcile_startup(self) -> None: ...

    async def drain(self) -> None: ...

    def set_exit_handler(self, handler) -> None: ...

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


def build_app(config: Config, *, managed_router: ManagedRouter):
    """One stateless endpoint using project-scoped credentials."""
    if managed_router is None:
        raise RuntimeError("a managed PostgreSQL router is required")
    mcp = FastMCP(
        "supervisor", host=config.host, port=config.port, stateless_http=True,
        transport_security=mcp_transport_security(config),
    )
    portal = register_tools(mcp, managed_router, delegate_actions=DELEGATE_ACTIONS)
    transport = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        await managed_router.reconcile_startup()
        try:
            async with transport.router.lifespan_context(transport):
                yield
        finally:
            await managed_router.drain()

    app = Starlette(routes=[Mount("", app=transport)], lifespan=lifespan)
    protected = BearerAuthMiddleware(app, authenticate_managed=managed_router.authenticate)

    if os.environ.get("SUPERVISOR_ACTIONS_ENABLED") == "on":
        from modules.bootstrap.interface.actions import actions_gateway
        protected = actions_gateway(protected, managed_router, os.environ["SUPERVISOR_ACTIONS_CONFIG"],
                                    os.environ["SUPERVISOR_ACTIONS_ORIGIN"])
    admin_secret = os.environ.get("SUPERVISOR_ADMIN_SECRET", "")
    if admin_secret:
        from modules.bootstrap.interface.management import CONNECTOR_PATHS, build_management
        vault_keys = load_vault_keys(os.environ)
        management = build_management(os.environ["SUPERVISOR_POSTGRES_DSN"], admin_secret,
                                      os.environ["SUPERVISOR_ADMIN_ORIGIN"],
                                      os.environ.get("SUPERVISOR_ADMIN_STATIC_DIR"),
                                      os.environ.get("SUPERVISOR_VIEWER_SECRET"),
                                      os.environ.get("SUPERVISOR_MANAGEMENT_SECRET_LOGIN", "on").strip().lower() != "off",
                                      vault_keys=vault_keys, portal=portal)
        if os.environ.get("SUPERVISOR_CHANGE_REVIEW") == "on":
            from modules.bootstrap.interface.change_review import install_change_review
            install_change_review(management, managed_router, os.environ["SUPERVISOR_ADMIN_ORIGIN"],
                                  enabled=True, secret_file=os.environ.get("SUPERVISOR_CHANGE_REVIEW_SECRET_FILE"))
        async def dispatch(scope, receive, send):
            path = scope.get("path", "")
            is_management = (path.startswith("/api/admin/") or path == "/admin"
                             or path.startswith("/admin/") or path in CONNECTOR_PATHS)
            target = management if scope["type"] == "http" and is_management else protected
            await target(scope, receive, send)
        return dispatch
    return protected


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # The standard HTTP client INFO message includes the configured gateway URL.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = Config.from_env()
    log.info("Supervisor MCP nghe tại %s:%s (endpoint /mcp)", config.host, config.port)
    dsn = os.environ.get("SUPERVISOR_POSTGRES_DSN", "").strip()
    profiles = os.environ.get("SUPERVISOR_MANAGED_PROFILES", "").strip()
    portal_enabled = os.environ.get("SUPERVISOR_PORTAL_ACTIVATION", "").strip().lower() == "on"
    if not dsn or not (profiles or portal_enabled):
        raise RuntimeError("managed runtime requires a PostgreSQL DSN and profiles or portal activation")
    from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
    if portal_enabled:
        root = os.environ.get("SUPERVISOR_SETUP_ROOT", "").strip()
        if not root or not os.environ.get("SUPERVISOR_ADMIN_SECRET", "").strip():
            raise RuntimeError("portal activation requires a setup root and management listener")
        models = tuple(model.strip() for model in os.environ.get("SUPERVISOR_PORTAL_REVIEWER_MODELS", "strong").split(",")
                       if model.strip())
        if not models:
            raise RuntimeError("portal activation requires an approved reviewer model")
        keys = load_vault_keys(os.environ)
        router = build_managed_router(dsn, profiles, portal_root=root,
                                      tool_cache=os.environ.get("SUPERVISOR_TOOL_CACHE"),
                                      reviewer_models=models, vault_keys=keys)
    else:
        router = build_managed_router(dsn, profiles)
    sys.exit(serve(config, router))


def serve(config: Config, router: ManagedRouter) -> int:
    """Run the shared listener; return the process exit code.

    On confirmed managed ownership loss (D2-c) the runtime has already stopped accepting work and
    cancelled in-flight verification and review. The host then stops the one shared listener (managed MCP and Web Admin) with a bounded graceful period, and a watchdog ends the process with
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

    router.set_exit_handler(on_ownership_lost)
    server.run()
    return EXIT_OWNERSHIP_LOST if lost.is_set() else 0


if __name__ == "__main__":
    main()
