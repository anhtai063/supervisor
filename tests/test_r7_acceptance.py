"""Advisory review routing with real Git verification and scoped MCP clients."""

import asyncio
import json

import psycopg
import pytest

from tests.gitrepo import Sandbox, git
from tests.support.mcp import managed_server, mcp_session
from tests.test_task_manifest import REQUIRED, manifest


@pytest.mark.parametrize("budget", [0, 1])
async def test_candidate_routes_review_without_overriding_hard_rules(tmp_path, schema_dsn, budget):
    sb = Sandbox(tmp_path)
    spec = manifest(REQUIRED, baseline=git(sb.dev, "rev-parse", "HEAD"))
    approved = tmp_path / "approved.md"
    approved.write_text(spec, encoding="utf-8")
    work = sb.commit({"TASK_MANIFEST.md": spec, "TASKS.md": "- [ ] Verify the current task\n"})
    finish = sb.commit({"TASKS.md": "- [x] Verify the current task\n",
                        "TASK_COMPLETIONS.md": "# Task Completions\n- T01@1\n"})
    with managed_server(schema_dsn, sb, budget_limit=budget, review_timeout=20,
                        manifest_path=str(approved)) as target:
        scope = {"workflow_id": str(target.workflow)}
        payload = {**scope, "request_id": "work", "summary": "synthetic report", "commit": work}

        async def report():
            async with mcp_session(target.base, token=target.agent) as agent:
                return await agent.call_tool("report_and_wait", payload)

        if budget:
            pending = asyncio.create_task(report())
            try:
                async with mcp_session(target.base, token=target.reviewer) as reviewer:
                    async with asyncio.timeout(15):
                        while True:
                            decision = await reviewer.call_tool("list_pending_decisions", scope)
                            assert not decision.isError
                            rows = json.loads(decision.content[0].text)
                            if rows:
                                break
                            await asyncio.sleep(0.05)
                    item, = rows
                    assert item["context"]["commit_sha"] == work
                    assert item["context"]["project_id"] == str(target.project)
                    assert item["context"]["workflow_id"] == str(target.workflow)
                    submitted = await reviewer.call_tool("submit_review", {
                        **scope, "decision_id": item["decision_id"], "context_digest": item["context_digest"],
                        "submission_id": "review-1", "action": "technical_review",
                    })
                    assert not submitted.isError
                reply = await pending
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
        else:
            reply = await report()
        assert not reply.isError
        answer = json.loads(reply.content[0].text)
        assert answer["verdict"] == "continue"
        expected = "Review the architecture" if budget else "Verify the current task"
        assert expected in answer["next_instruction"]
        async with mcp_session(target.base, token=target.agent) as agent:
            tools = {tool.name for tool in (await agent.list_tools()).tools}
            assert {"report_and_wait", "get_report_status"} <= tools and "ping" not in tools
            replay = await agent.call_tool("report_and_wait", payload)
            assert replay.content[0].text == reply.content[0].text
            done = await agent.call_tool("report_and_wait", {
                **scope, "request_id": "finish", "summary": "verified finished", "commit": finish,
                "task_id": "T01", "manifest_revision": 1,
            })
            assert not done.isError and json.loads(done.content[0].text)["verdict"] == "done"
    with psycopg.connect(schema_dsn) as db:
        rows = db.execute(
            "SELECT request_id, response->>'verdict', review_submission->>'action' FROM managed_report_requests "
            "WHERE project_id=%s AND workflow_id=%s ORDER BY round_no", (target.project, target.workflow),
        ).fetchall()
        assert rows == [("work", "continue", "technical_review" if budget else None), ("finish", "done", None)]
