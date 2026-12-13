"""Transport liveness and managed tool contract."""
import json

import pytest

from tests.support.mcp import mcp_session


async def test_managed_tool_discovery(mcp_target):
    async with mcp_session(mcp_target.base, token=mcp_target.agent) as session:
        names = {tool.name for tool in (await session.list_tools()).tools}
        assert {"report_and_wait", "get_report_status", "list_pending_decisions", "submit_review"} <= names
        assert "ping" not in names
        await session.send_ping()


@pytest.mark.parametrize("request_id", ["", "bad id", "x" * 129, "x", "x" * 128])
async def test_status_request_boundaries(mcp_target, request_id):
    async with mcp_session(mcp_target.base, token=mcp_target.agent) as session:
        result = await session.call_tool("get_report_status", {
            "workflow_id": str(mcp_target.workflow), "request_id": request_id,
        })
        if request_id in ("", "bad id") or len(request_id) > 128:
            assert result.isError
        else:
            assert not result.isError and json.loads(result.content[0].text)["status"] == "unknown_request"
