import asyncio
import json

import httpx

from config import Config
from storage import Storage
from tests.conftest import TOKEN, start_server
from tests.test_ping import mcp_session
from verifier import Verifier, VerifyResult


REVIEW_TOKEN = "synthetic-review-only"


async def test_external_mcp_decision_uses_existing_endpoint_with_role_separation(tmp_path, monkeypatch):
    monkeypatch.setattr(Verifier, "verify", lambda *_: VerifyResult("pass", tasks_md="- [ ] fixture"))
    cfg = Config(token=TOKEN, host="127.0.0.1", port=0, data_dir=str(tmp_path),
                 decision_mode="external_mcp", decision_review_token=REVIEW_TOKEN, decision_wait_sec=10)
    payload = {"request_id": "fixture", "summary": "fixture report", "commit": "a" * 40}
    with start_server(cfg) as (base, _):
        async with httpx.AsyncClient() as http:
            denied = await http.post(base + "/mcp", headers={"Authorization": f"Bearer {REVIEW_TOKEN}"})
            assert denied.status_code == 401

        async def report():
            async with mcp_session(base + "/v2") as agent:
                assert (await agent.call_tool("list_pending_decisions")).isError
                return await agent.call_tool("report_and_wait", payload)

        waiter = asyncio.create_task(report())
        try:
            async with mcp_session(base + "/v2", token=REVIEW_TOKEN) as reviewer:
                assert (await reviewer.call_tool("report_and_wait", payload)).isError
                assert (await reviewer.call_tool("get_report_status", {"request_id": "fixture"})).isError
                cross = await reviewer.call_tool("list_pending_decisions", {"workflow_id": 2})
                assert json.loads(cross.content[0].text) == []
                async with asyncio.timeout(8):
                    while True:
                        listed = await reviewer.call_tool("list_pending_decisions")
                        rows = json.loads(listed.content[0].text)
                        if rows:
                            break
                        await asyncio.sleep(0.05)
                proposal = {"decision_id": rows[0]["decision_id"], "submission_id": "once", "action": "blocked"}
                assert (await reviewer.call_tool("submit_review", {**proposal, "action": "done"})).isError
                assert not (await reviewer.call_tool("submit_review", proposal)).isError
                assert not (await reviewer.call_tool("submit_review", proposal)).isError
                assert (await reviewer.call_tool("submit_review", {**proposal, "action": "continue"})).isError
            answer = await waiter
            assert not answer.isError and json.loads(answer.content[0].text)["verdict"] == "blocked"
        finally:
            if not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
        async with mcp_session(base + "/v2") as agent:
            replay = await agent.call_tool("report_and_wait", payload)
            assert replay.content[0].text == answer.content[0].text
    rows = Storage(tmp_path).recent()
    assert len(rows) == 1 and rows[0]["source"] == "external_mcp"
