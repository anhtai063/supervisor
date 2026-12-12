import json
from contextlib import closing

import httpx

from modules.legacy.config import Config
from modules.legacy.storage import Storage, connect
from tests.conftest import TOKEN, start_server
from tests.support.mcp import mcp_session


async def test_status_auth_scope_pending_and_finalized_without_writes(tmp_path):
    config = Config(token=TOKEN, host="127.0.0.1", port=0, data_dir=str(tmp_path), repo_path=str(tmp_path))
    store = Storage(tmp_path)
    query = "get_report_status"
    with start_server(config) as (base, _):
        async with httpx.AsyncClient() as client:
            denied = await client.post(base + "/v2/mcp", json={"method": "tools/call", "name": query})
            assert denied.status_code == 401
        store.register_request("pending", "a" * 64, executable=("a" * 40, False))
        store.register_request("running", "a" * 64, executable=("a" * 40, False))
        claim = store.claim_request("running", "test-worker")
        assert claim is not None
        async with mcp_session(base + "/v2") as session:
            async def status(request_id, **extra):
                result = await session.call_tool(query, {"request_id": request_id, **extra})
                assert not result.isError
                return json.loads(result.content[0].text)

            assert (await status("pending"))["status"] == "registered"
            assert (await status("running"))["status"] == "running"
            assert (await status("missing"))["status"] == "unknown_request"
            assert store.reconcile_claim(claim)
            assert (await status("running"))["status"] == "reconcile"

            with closing(connect(store.path)) as db:
                db.execute("INSERT INTO workflows VALUES (2, 1, 'other-workflow')")
                db.execute("INSERT INTO requests (workflow_id,request_id,fingerprint,state,created_at,updated_at) "
                           "VALUES (2,'other',?,'registered','now','now')", ("b" * 64,))
            assert (await status("other", workflow_id=2))["status"] == "unknown_request"
            assert (await status("other"))["status"] == "unknown_request"

            payload = {"request_id": "done", "summary": "BLOCKED: fixture", "commit": "a" * 40}
            response = await session.call_tool("report_and_wait", payload)
            assert not response.isError
            historical = json.loads(response.content[0].text)
            before = store.path.read_bytes()
            (tmp_path / "STOP").touch()
            for _ in range(2):
                assert await status("done") == {
                    "request_id": "done", "status": "finalized", "session": 1, "round": 1,
                    "canonical_sha": None, "result": historical, "stop_active": True,
                }
            assert (await status("missing"))["stop_active"] is True
            assert len(store.recent()) == 1
            assert store.path.read_bytes() == before
        async with mcp_session(base) as legacy:
            assert query not in {tool.name for tool in (await legacy.list_tools()).tools}
