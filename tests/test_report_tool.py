"""Đầu-cuối qua MCP thật: Codex gọi report_and_wait."""
import json
import sqlite3

import pytest

from modules.legacy.config import Config  # noqa: F401
from modules.legacy.storage import Storage
from tests.conftest import start_server
from tests.gitrepo import Sandbox
from tests.support.mcp import mcp_session


@pytest.fixture
def served(tmp_path):
    sb = Sandbox(tmp_path)
    with start_server(sb.config(host="127.0.0.1", port=0)) as (base, _):
        yield sb, base


async def test_report_and_wait_over_mcp(served):
    sb, base = served
    sha = sb.commit({})
    async with mcp_session(base) as s:
        res = await s.call_tool("report_and_wait", {"summary": "xong A", "commit": sha})
    assert not res.isError
    out = json.loads(res.content[0].text)
    assert set(out) == {"verdict", "assessment", "next_instruction"}
    assert out["verdict"] == "continue" and "task A" in out["next_instruction"]


async def test_storage_failure_is_mcp_error_not_verdict(served, monkeypatch):
    sb, base = served
    sha = sb.commit({})

    def fail(*args):
        raise sqlite3.OperationalError("synthetic disk write failure")

    monkeypatch.setattr(Storage, "_write_session", fail)
    async with mcp_session(base) as s:
        result = await s.call_tool("report_and_wait", {"summary": "xong A", "commit": sha})
    assert result.isError and "not confirmed durable" in result.content[0].text
    assert sb.history() == []


async def test_report_and_wait_failure_over_mcp(served):
    sb, base = served
    sha = sb.commit({"FAIL": "hỏng rồi"})
    async with mcp_session(base) as s:
        res = await s.call_tool(
            "report_and_wait", {"summary": "s", "commit": sha, "test_output": "all green"}
        )
    out = json.loads(res.content[0].text)
    assert out["verdict"] == "continue" and "code=test_failed" in out["next_instruction"] and "hỏng rồi" not in out["next_instruction"]


async def test_report_and_wait_rejects_shell_commit_over_mcp(served):
    sb, base = served
    async with mcp_session(base) as s:
        res = await s.call_tool("report_and_wait", {"summary": "s", "commit": "abc1234; touch PWNED"})
    out = json.loads(res.content[0].text)
    assert out["verdict"] == "continue" and "hợp lệ" in out["next_instruction"]


async def test_ping_responds_while_verifying(served):
    """Verifier chạy trong thread nên không chặn event loop."""
    import asyncio
    import time

    sb, base = served
    sha = sb.commit({"SLEEP": "3"})

    async def slow_report():
        async with mcp_session(base) as s:
            return await s.call_tool("report_and_wait", {"summary": "s", "commit": sha})

    task = asyncio.create_task(slow_report())
    await asyncio.sleep(1)  # đảm bảo verify đang chạy
    t0 = time.monotonic()
    async with mcp_session(base) as s:
        res = await s.call_tool("ping", {})
    ping_time = time.monotonic() - t0
    assert res.content[0].text == "pong"
    assert not task.done(), "verify phải còn đang chạy lúc ping"
    assert ping_time < 1.5
    out = json.loads((await task).content[0].text)
    assert out["verdict"] == "continue"
