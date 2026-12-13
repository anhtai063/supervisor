"""Submit advisory decisions through a project-bound Reviewer MCP session."""
import asyncio
from contextlib import suppress
from datetime import timedelta
from functools import partial
import json
import os
from pathlib import Path
import signal
import sys
from threading import Thread
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_tool.reviewer.reviewer_worker import MAX_INFERENCE_SEC, process_one_decision, run_codex_inference


async def review(request):
    workflow = request["workflow_id"]
    provider_proxy = request["provider_proxy"]
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + request["token"]}, timeout=30, trust_env=False,
    ) as http:
        async with streamable_http_client(request["mcp_url"], http_client=http) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=30)) as session:
                await session.initialize()
                result = await session.call_tool("list_pending_decisions", {"workflow_id": workflow})
                if result.isError or not result.content:
                    return False
                pending = json.loads(result.content[0].text)
                decision_id = request.get("decision_id")
                decisions = (
                    row for row in pending
                    if ((row.get("context") or {}).get("activation_probe") is True) == (decision_id is not None)
                    and (decision_id is None or row["decision_id"] == decision_id)
                )
                resources = Path(__file__).resolve().parent
                inference = partial(run_codex_inference, provider_base_url=provider_proxy) if provider_proxy else None
                schema = Path(request.get("schema", resources / "reviewer_schema.json"))
                instructions = Path(request.get("instructions", resources / "REVIEWER_INSTRUCTIONS.md"))
                for decision in decisions:
                    expires_ms = decision.get("expires_ms")
                    remaining = MAX_INFERENCE_SEC + 90 if expires_ms is None else float(expires_ms) / 1000 - time.time()
                    if remaining <= 0:
                        continue
                    try:
                        async with asyncio.timeout(remaining):
                            accepted = await process_one_decision(
                                session, decision, repo_path=Path(request["repo_path"]), codex_bin=request["codex_bin"],
                                model=request["model"], schema_path=schema,
                                instructions_text=instructions.read_text(encoding="utf-8"),
                                workflow_id=workflow, project_id=request["project_id"], inference=inference,
                            )
                    except TimeoutError:
                        accepted = False
                    if decision_id is not None:
                        return accepted
                return decision_id is None


async def run(request, control_fd):
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(review(request))

    def watch_parent():
        # Blocking raw pipe reads also work on Windows, where connect_read_pipe does not.
        with suppress(OSError, RuntimeError):
            if not os.read(control_fd, 1):
                loop.call_soon_threadsafe(task.cancel)

    if os.name == "posix":
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    Thread(target=watch_parent, daemon=True).start()
    try:
        return await task
    except asyncio.CancelledError:
        return False
    finally:
        if os.name == "posix":
            loop.remove_signal_handler(signal.SIGTERM)


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.readline())
    raise SystemExit(0 if asyncio.run(run(request, sys.stdin.fileno())) else 1)
