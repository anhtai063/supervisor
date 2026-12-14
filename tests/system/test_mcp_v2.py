"""Single endpoint transport, workflow authority and durable replay."""
import json

import httpx
import psycopg

from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
from modules.bootstrap.interface.server import Config
from tests.conftest import start_server
from tests.gitrepo import Sandbox
from tests.support.mcp import managed_server, mcp_session
from tests.test_auth import INIT


REPORT = {"request_id": "r2-request", "summary": "BLOCKED: private reason", "commit": "a" * 40}


def test_mcp_accepts_only_configured_https_and_direct_hosts(tmp_path, monkeypatch, schema_dsn):
    origin = "https://supervisor.example.test"
    monkeypatch.setenv("SUPERVISOR_MCP_HTTPS_ORIGIN", origin)
    with managed_server(schema_dsn, Sandbox(tmp_path)) as target:
        headers = {"Authorization": f"Bearer {target.agent}", "Accept": "application/json, text/event-stream"}
        with httpx.Client(base_url=target.base, headers=headers) as client:
            for host in ("supervisor.example.test", f"127.0.0.1:{target.port}"):
                assert client.post("/mcp", headers={"Host": host}, json=INIT).status_code == 200
            assert client.post("/mcp", headers={"Host": "foreign.example.test"}, json=INIT).status_code == 421
            denied = client.post("/mcp", headers={
                "Host": "supervisor.example.test", "Origin": "https://foreign.example.test",
            }, json=INIT)
            assert denied.status_code == 403
            assert client.post("/v2/mcp", json=INIT).status_code == 401


async def test_replay_conflict_and_missing_scope(mcp_target):
    request = {**REPORT, "workflow_id": str(mcp_target.workflow)}
    async with mcp_session(mcp_target.base, token=mcp_target.agent) as session:
        first = await session.call_tool("report_and_wait", request)
        assert not first.isError
        response = first.content[0].text
        assert json.loads(response)["verdict"] == "blocked"
        assert "private reason" not in response
    async with mcp_session(mcp_target.base, token=mcp_target.agent) as session:
        replay = await session.call_tool("report_and_wait", request)
        assert not replay.isError and replay.content[0].text == response
        conflict = await session.call_tool("report_and_wait", {**request, "test_output": "changed"})
        assert conflict.isError and "different payload" in conflict.content[0].text
        assert (await session.call_tool("report_and_wait", REPORT)).isError
        assert (await session.call_tool("report_and_wait", {
            "workflow_id": str(mcp_target.workflow), "summary": REPORT["summary"], "commit": REPORT["commit"],
        })).isError


async def test_request_id_remains_bound_beyond_replay_minimum(tmp_path, schema_dsn):
    with managed_server(schema_dsn, Sandbox(tmp_path)) as target:
        request = {**REPORT, "workflow_id": str(target.workflow)}
        async with mcp_session(target.base, token=target.agent) as session:
            first = await session.call_tool("report_and_wait", request)
            assert not first.isError
    with psycopg.connect(schema_dsn) as db:
        db.execute("UPDATE managed_report_requests SET created_at=now()-interval '1 year', updated_at=now()-interval '1 year'")
    router = build_managed_router(schema_dsn, str(target.profile))
    with start_server(Config("127.0.0.1", 0), managed_router=router) as (base, _):
        async with mcp_session(base, token=target.agent) as session:
            replay = await session.call_tool("report_and_wait", request)
            assert not replay.isError and replay.content[0].text == first.content[0].text
            assert (await session.call_tool("report_and_wait", {**request, "commit": "b" * 40})).isError
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT count(*) FROM managed_report_requests").fetchone() == (1,)
