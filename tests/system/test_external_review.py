import asyncio
import json
from uuid import uuid4

import psycopg

from testkit.gitrepo import Sandbox
from tests.support.mcp import managed_server, mcp_session


async def test_external_mcp_decision_uses_existing_endpoint_with_role_separation(tmp_path, schema_dsn):
    repo = Sandbox(tmp_path)
    sha = repo.commit({"TASKS.md": "- [ ] private repo text"})
    with managed_server(schema_dsn, repo, budget_limit=1, review_timeout=15) as target:
        scope = {"workflow_id": str(target.workflow)}
        payload = {**scope, "request_id": "fixture", "summary": "private report sentinel", "commit": sha}

        async def report():
            async with mcp_session(target.base, token=target.agent) as agent:
                assert (await agent.call_tool("list_pending_decisions", scope)).isError
                return await agent.call_tool("report_and_wait", payload)

        waiter = asyncio.create_task(report())
        try:
            async with mcp_session(target.base, token=target.reviewer) as reviewer:
                assert (await reviewer.call_tool("report_and_wait", payload)).isError
                assert (await reviewer.call_tool("get_report_status", {**scope, "request_id": "fixture"})).isError
                cross = await reviewer.call_tool("list_pending_decisions", {"workflow_id": str(uuid4())})
                assert cross.isError
                async with asyncio.timeout(8):
                    while True:
                        listed = await reviewer.call_tool("list_pending_decisions", scope)
                        rows = json.loads(listed.content[0].text)
                        if rows:
                            break
                        await asyncio.sleep(0.05)
                record = rows[0]
                assert set(record["context"]) == {
                    "project_id", "workflow_id", "scope_id", "commit_sha", "hard_rule", "verifier_status", "verifier_phase", "exit_code",
                    "timed_out", "diagnostic_code", "manifest_revision", "manifest_digest", "task_id",
                }
                assert record["context"]["scope_id"] == f"fixture-{target.project}"
                assert record["context"]["project_id"] == str(target.project)
                assert record["context"]["workflow_id"] == str(target.workflow)
                assert record["context"]["commit_sha"] == payload["commit"]
                assert "private" not in listed.content[0].text
                proposal = {**scope, "decision_id": record["decision_id"], "context_digest": record["context_digest"],
                            "submission_id": "once", "action": "scope_change"}
                assert (await reviewer.call_tool("submit_review", {**proposal, "context_digest": "0" * 64})).isError
                assert (await reviewer.call_tool("submit_review", {**proposal, "action": "done"})).isError
                assert not (await reviewer.call_tool("submit_review", proposal)).isError
                assert not (await reviewer.call_tool("submit_review", proposal)).isError
                assert (await reviewer.call_tool("submit_review", {**proposal, "action": "continue"})).isError
            answer = await waiter
            assert not answer.isError
            verdict = json.loads(answer.content[0].text)
            assert verdict["verdict"] == "blocked" and "PO" in verdict["assessment"]
        finally:
            if not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
        async with mcp_session(target.base, token=target.agent) as agent:
            replay = await agent.call_tool("report_and_wait", payload)
            assert replay.content[0].text == answer.content[0].text
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT review_submission->>'action' FROM managed_report_requests").fetchall() == [
            ("scope_change",),
        ]
