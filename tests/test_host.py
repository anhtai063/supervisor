"""Host header: tên miền tailnet và IP Tailscale 100.x phải được chấp nhận
khi bind 0.0.0.0 (cấu hình triển khai). Khi bind loopback, SDK bật chặn Host lạ."""
import httpx
import pytest

from modules.legacy.config import Config
from tests.conftest import TOKEN, start_server

INIT = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "t", "version": "0"}},
}


def _init(base, host, port):
    return httpx.post(
        base + "/mcp", json=INIT, timeout=5,
        headers={
            "Host": f"{host}:{port}",
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )


@pytest.fixture(scope="module")
def wildcard_server(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("wildcard-server-data")
    with start_server(Config(token=TOKEN, host="0.0.0.0", port=0,
                             data_dir=str(data_dir))) as (base, port):
        yield base, port


@pytest.mark.parametrize("host", ["linux.tailnet.ts.net", "100.101.102.103"])
def test_bind_all_accepts_tailnet_hosts(wildcard_server, host):
    base, port = wildcard_server
    assert _init(base, host, port).status_code == 200


def test_loopback_bind_blocks_foreign_host(tmp_path):
    with start_server(Config(token=TOKEN, host="127.0.0.1", port=0,
                             data_dir=str(tmp_path))) as (base, port):
        assert _init(base, "127.0.0.1", port).status_code == 200
        assert _init(base, "linux.tailnet.ts.net", port).status_code == 421
        assert _init(base, "100.101.102.103", port).status_code == 421
