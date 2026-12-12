"""Isolated decision routing with real Git verification and protocol clients."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from modules.legacy.storage import Storage
from tests.conftest import start_server
from tests.gitrepo import Sandbox
from tests.test_external_review import REVIEW_TOKEN
from tests.support.mcp import mcp_session
from tests.test_r6_acceptance import serve_gateway


async def test_candidate_routes_each_mode_without_override_or_manual_transfer(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    sb = Sandbox(repo)
    work = sb.commit({"TASKS.md": "- [ ] Verify the current task\n"})
    finish = sb.commit({"TASKS.md": "- [x] Verify the current task\n"})
    common = sb.config(host="127.0.0.1", port=0, decision_scope="acceptance")
    for mode in ("internal_llm", "external_api", "external_mcp"):
        with serve_gateway(delegated=mode == "external_api") as (url, calls):
            cfg = replace(
                common, data_dir=str(tmp_path / mode), decision_mode=mode,
                llm_url=url, llm_key="fixture-internal-key",
                decision_api_url=url, decision_api_key="fixture-external-api-key", decision_api_model="remote-model",
                decision_review_token=REVIEW_TOKEN, decision_wait_sec=20,
            )
            with start_server(cfg) as (base, _):
                payload = {"request_id": "work", "summary": "synthetic report", "commit": work}

                async def report():
                    async with mcp_session(base + "/v2") as agent:
                        return await agent.call_tool("report_and_wait", payload)

                if mode == "external_mcp":
                    pending = asyncio.create_task(report())
                    try:
                        async with mcp_session(base + "/v2", token=REVIEW_TOKEN) as reviewer:
                            async with asyncio.timeout(15):
                                while not (rows := json.loads((await reviewer.call_tool(
                                    "list_pending_decisions",
                                )).content[0].text)):
                                    await asyncio.sleep(0.05)
                            item = rows[0]
                            assert item["context"]["commit_sha"] == work
                            submitted = await reviewer.call_tool("submit_review", {
                                "decision_id": item["decision_id"], "context_digest": item["context_digest"],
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
                if mode == "external_mcp":
                    assert "Review the architecture" in answer["next_instruction"]
                async with mcp_session(base + "/v2") as agent:
                    replay = await agent.call_tool("report_and_wait", payload)
                    assert replay.content[0].text == reply.content[0].text
                    done = await agent.call_tool("report_and_wait", {
                        "request_id": "finish", "summary": "verified finished", "commit": finish,
                    })
                    assert not done.isError and json.loads(done.content[0].text)["verdict"] == "done"
                async with mcp_session(base) as legacy:
                    assert {tool.name for tool in (await legacy.list_tools()).tools} == {"ping", "report_and_wait"}
                    assert (await legacy.call_tool("ping")).content[0].text == "pong"
            expected = [] if mode == "external_mcp" else [
                ("/chat/completions", "strong" if mode == "internal_llm" else "remote-model"),
            ] * 2
            assert calls == expected
            rounds = Storage(Path(cfg.data_dir)).recent()
            source = "llm" if mode == "internal_llm" else mode
            assert [(row["verdict"], row["source"]) for row in rounds] == [
                ("continue", source), ("done", "hard_rule"),
            ]
