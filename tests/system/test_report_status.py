import json
from uuid import uuid4

import httpx
import psycopg

from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
from tests.support.mcp import mcp_session


async def test_status_auth_scope_pending_and_finalized_without_writes(mcp_target, schema_dsn):
    store = ManagedReportStorage(schema_dsn)
    scope = mcp_target.project, mcp_target.workflow
    query = "get_report_status"
    async with httpx.AsyncClient() as client:
        denied = await client.post(mcp_target.base + "/mcp", json={"method": "tools/call", "name": query})
        assert denied.status_code == 401
    store.register(*scope, "pending", "a" * 64)
    store.register(*scope, "running", "a" * 64)
    claim = store.claim(*scope, "running", uuid4())
    assert claim is not None
    async with mcp_session(mcp_target.base, token=mcp_target.agent) as session:
        workflow = str(mcp_target.workflow)

        async def status(request_id):
            result = await session.call_tool(query, {"request_id": request_id, "workflow_id": workflow})
            assert not result.isError
            return json.loads(result.content[0].text)

        assert (await status("pending"))["status"] == "queued"
        assert (await status("running"))["status"] == "running"
        assert (await status("missing"))["status"] == "unknown_request"
        assert store.interrupt(claim)
        assert (await status("running"))["status"] == "interrupted"
        assert (await session.call_tool(query, {"workflow_id": str(uuid4()), "request_id": "running"})).isError
        payload = {"request_id": "done", "workflow_id": workflow, "summary": "BLOCKED: fixture", "commit": "a" * 40}
        response = await session.call_tool("report_and_wait", payload)
        assert not response.isError
        historical = json.loads(response.content[0].text)
        assert store.set_stop(*scope, True)
        with psycopg.connect(schema_dsn) as db:
            sql = "SELECT xmin, * FROM managed_report_requests ORDER BY request_id"
            before = db.execute(sql).fetchall()
            for _ in range(2):
                assert await status("done") == {
                    "request_id": "done", "status": "finalized", "result": historical, "stop_active": True,
                }
            assert (await status("missing"))["stop_active"] is True
            assert db.execute(sql).fetchall() == before
