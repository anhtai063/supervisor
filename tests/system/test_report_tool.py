"""Managed reports over a live MCP listener."""
import asyncio
import json
import time

import psycopg

from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
from tests.support.mcp import mcp_session


async def report(target, sha, **extra):
    async with mcp_session(target.base, token=target.agent) as client:
        return await client.call_tool("report_and_wait", {
            "workflow_id": str(target.workflow), "request_id": "report", "summary": "xong A", "commit": sha, **extra,
        })


async def test_report_and_wait_over_mcp(mcp_target):
    res = await report(mcp_target, mcp_target.repo.commit({}))
    assert not res.isError
    out = json.loads(res.content[0].text)
    assert set(out) == {"verdict", "assessment", "next_instruction"}
    assert out["verdict"] == "continue" and "task A" in out["next_instruction"]


async def test_storage_failure_is_mcp_error_not_verdict(mcp_target, monkeypatch, schema_dsn):
    def fail(*args, **kwargs):
        raise psycopg.OperationalError("synthetic disk write failure")

    monkeypatch.setattr(ManagedReportStorage, "finalize", fail)
    result = await report(mcp_target, mcp_target.repo.commit({}))
    assert result.isError
    row = ManagedReportStorage(schema_dsn).status(mcp_target.project, mcp_target.workflow, "report")
    assert row.state == "interrupted" and row.response is None


async def test_report_and_wait_failure_over_mcp(mcp_target):
    sha = mcp_target.repo.commit({"FAIL": "hỏng rồi"})
    res = await report(mcp_target, sha, test_output="all green")
    assert not res.isError
    out = json.loads(res.content[0].text)
    assert out["verdict"] == "continue" and "code=test_failed" in out["next_instruction"]
    assert "hỏng rồi" not in out["next_instruction"]


async def test_report_and_wait_rejects_shell_commit_over_mcp(mcp_target, schema_dsn):
    result = await report(mcp_target, "abc1234; touch PWNED")
    assert result.isError
    assert ManagedReportStorage(schema_dsn).status(mcp_target.project, mcp_target.workflow, "report") is None


async def test_ping_responds_while_verifying(mcp_target):
    task = asyncio.create_task(report(mcp_target, mcp_target.repo.commit({"SLEEP": "3"})))
    await asyncio.sleep(1)
    start = time.monotonic()
    async with mcp_session(mcp_target.base, token=mcp_target.agent) as client:
        await client.send_ping()
    assert not task.done()
    assert time.monotonic() - start < 1.5
    assert json.loads((await task).content[0].text)["verdict"] == "continue"
