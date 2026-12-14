"""Restart a managed MCP listener against its existing workflow profile."""

from tests.bootstrap.runtime import build_managed_router
from tests.bootstrap.listener import Config
from tests.support.server import start_server


def restart(dsn, target):
    router = build_managed_router(dsn, str(target.profile))
    return start_server(Config(host="127.0.0.1", port=0), managed_router=router)
