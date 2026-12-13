"""Host header: tên miền tailnet và IP Tailscale 100.x phải được chấp nhận
khi bind 0.0.0.0 (cấu hình triển khai). Khi bind loopback, SDK bật chặn Host lạ."""
import httpx
import pytest

from tests.gitrepo import Sandbox
from tests.support.mcp import managed_server

INIT = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "t", "version": "0"}},
}


def _init(target, host):
    return httpx.post(
        target.base + "/mcp", json=INIT, timeout=5,
        headers={
            "Host": f"{host}:{target.port}",
            "Authorization": f"Bearer {target.agent}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )


@pytest.mark.parametrize("host", ["linux.tailnet.ts.net", "100.101.102.103"])
def test_bind_all_accepts_tailnet_hosts(schema_dsn, tmp_path, host):
    with managed_server(schema_dsn, Sandbox(tmp_path), host="0.0.0.0") as target:
        assert _init(target, host).status_code == 200


def test_loopback_bind_blocks_foreign_host(mcp_target):
    assert _init(mcp_target, "127.0.0.1").status_code == 200
    assert _init(mcp_target, "linux.tailnet.ts.net").status_code == 421
    assert _init(mcp_target, "100.101.102.103").status_code == 421
