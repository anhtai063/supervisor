import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

from modules.legacy import storage
from modules.legacy.config import Config
from modules.legacy.engine import Engine
from server import build_app
from tests.support.mcp import mcp_session


REPORT = {"request_id": "r2-request", "summary": "BLOCKED: private reason", "commit": "a" * 40}


@pytest.mark.parametrize("path", ["/mcp", "/v2/mcp"])
def test_mcp_accepts_only_configured_https_and_direct_hosts(tmp_path, monkeypatch, path):
    origin = "https://supervisor.example.test"
    monkeypatch.setenv("SUPERVISOR_MCP_HTTPS_ORIGIN", origin)
    config = Config(token="test-token", host="100.64.0.1", port=8765, data_dir=str(tmp_path))
    headers = {"Authorization": "Bearer test-token", "Accept": "application/json, text/event-stream"}
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
    }}
    with TestClient(build_app(config)) as client:
        for host in ("supervisor.example.test", "100.64.0.1:8765"):
            response = client.post(path, headers={**headers, "Host": host}, json=initialize)
            assert response.status_code == 200
        assert client.post(path, headers={**headers, "Host": "foreign.example.test"}, json=initialize).status_code == 421
        denied = client.post(path, headers={**headers, "Host": "supervisor.example.test", "Origin": "https://foreign.example.test"},
                             json=initialize)
        assert denied.status_code == 403


async def test_v2_uses_same_authentication_boundary(server_url):
    async with httpx.AsyncClient() as client:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            response = await client.post(server_url + "/v2/mcp", headers=headers, json={})
            assert response.status_code == 401


async def test_v2_replay_conflict_and_legacy_contract(server_url):
    async with mcp_session(server_url + "/v2") as session:
        first = await session.call_tool("report_and_wait", REPORT)
        assert not first.isError
        response = first.content[0].text
        assert json.loads(response)["verdict"] == "blocked"
        assert REPORT["summary"] not in response
        assert "private reason" not in response

    async with mcp_session(server_url + "/v2") as session:
        replay = await session.call_tool("report_and_wait", REPORT)
        assert not replay.isError and replay.content[0].text == response
        conflict = await session.call_tool("report_and_wait", {**REPORT, "test_output": "changed"})
        assert conflict.isError and "different payload" in conflict.content[0].text

    async with mcp_session(server_url) as session:
        result = await session.call_tool(
            "report_and_wait", {"summary": REPORT["summary"], "commit": REPORT["commit"]},
        )
        assert not result.isError
        assert json.loads(result.content[0].text)["assessment"] == "private reason"


async def test_request_id_remains_bound_beyond_replay_minimum(tmp_path, monkeypatch):
    config = Config(token="token", data_dir=str(tmp_path))
    monkeypatch.setattr(storage, "utc_now", lambda: "2026-01-01T00:00:00+00:00")
    engine = Engine(config)
    first, second = await asyncio.gather(*(engine.report_and_wait_v2(**REPORT) for _ in range(2)))
    assert first == second

    monkeypatch.setattr(storage, "utc_now", lambda: "2027-01-01T00:00:00+00:00")
    restarted = Engine(config)
    assert await restarted.report_and_wait_v2(**REPORT) == first
    with pytest.raises(storage.RequestConflict):
        await restarted.report_and_wait_v2(**{**REPORT, "commit": "b" * 40})
    assert len(restarted.storage.recent()) == 1
