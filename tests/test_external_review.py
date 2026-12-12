import asyncio
import json

import httpx

from modules.legacy.config import Config
from modules.legacy.storage import Storage
from tests.conftest import TOKEN, start_server
from tests.support.mcp import mcp_session
from modules.verification.application.verifier import Verifier, VerifyResult


REVIEW_TOKEN = "synthetic-review-only"


async def test_external_mcp_decision_uses_existing_endpoint_with_role_separation(tmp_path, monkeypatch):
    monkeypatch.setattr(Verifier, "verify", lambda _, sha: VerifyResult(
        "pass", phase="test", exit_code=0, resolved_commit=sha, tasks_md="- [ ] private repo text",
    ))
    cfg = Config(token=TOKEN, host="127.0.0.1", port=0, data_dir=str(tmp_path),
                 decision_mode="external_mcp", decision_review_token=REVIEW_TOKEN, decision_wait_sec=10,
                 decision_scope="approved-fixture")
    payload = {"request_id": "fixture", "summary": "private report sentinel", "commit": "a" * 40}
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
                record = rows[0]
                assert set(record["context"]) == {
                    "scope_id", "commit_sha", "hard_rule", "verifier_status", "verifier_phase", "exit_code",
                    "timed_out", "diagnostic_code", "manifest_revision", "manifest_digest", "task_id",
                }
                assert record["context"]["scope_id"] == "approved-fixture"
                assert record["context"]["commit_sha"] == payload["commit"]
                assert "private" not in listed.content[0].text
                proposal = {"decision_id": record["decision_id"], "context_digest": record["context_digest"],
                            "submission_id": "once", "action": "scope_change"}
                assert (await reviewer.call_tool("submit_review", {**proposal, "context_digest": "0" * 64})).isError
                assert (await reviewer.call_tool("submit_review", {**proposal, "action": "done"})).isError
                assert not (await reviewer.call_tool("submit_review", proposal)).isError
                assert not (await reviewer.call_tool("submit_review", proposal)).isError
                assert (await reviewer.call_tool("submit_review", {**proposal, "action": "continue"})).isError
            answer = await waiter
            assert not answer.isError and json.loads(answer.content[0].text)["rule"] == "human_po_required"
        finally:
            if not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
        async with mcp_session(base + "/v2") as agent:
            replay = await agent.call_tool("report_and_wait", payload)
            assert replay.content[0].text == answer.content[0].text
    rows = Storage(tmp_path).recent()
    assert len(rows) == 1 and rows[0]["source"] == "external_mcp"
