"""Cross-repository acceptance using the candidate MCP server and pilot client."""

import asyncio
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from modules.legacy.llm_metrics import metrics
from modules.legacy.storage import Storage
from modules.ops.interface.storage_admin import backup, export_history, restore
from tests.conftest import start_server
from tests.gitrepo import Sandbox, command, git
from tests.support.mcp import mcp_session
from tests.test_task_manifest import manifest


PILOT_SHA = "b0ed5bb0a96d9e3a9de2031524f83afb816781e3"
PRIVATE_RESPONSE = "private acceptance gateway reply"
RUNNER = """import pathlib
import subprocess
import sys
import time

gate = pathlib.Path(sys.argv[1])
if pathlib.Path("HOLD").exists():
    (gate / "started").touch()
    deadline = time.monotonic() + 25
    while not (gate / "release").exists():
        if time.monotonic() > deadline:
            raise SystemExit("acceptance fixture gate did not release")
        time.sleep(0.02)
raise SystemExit(subprocess.call([sys.executable, "-B", "-m", "unittest", "discover", "-q"]))
"""


@contextmanager
def serve_gateway(*, delegated=False):
    calls = []

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, body["model"]))
            answer_fields = {
                "verdict": "continue", "assessment": PRIVATE_RESPONSE,
                "next_instruction": "Run the required tests.",
            }
            if delegated:
                context = body["messages"][1]["content"]
                answer_fields = {"action": "continue", "context_digest": hashlib.sha256(context.encode()).hexdigest()}
            answer = "malformed" if len(calls) == 1 else json.dumps(answer_fields)
            response = json.dumps({
                "choices": [{"message": {"content": answer}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls
        finally:
            server.shutdown()
            thread.join()


def pilot_snapshot(tmp_path, monkeypatch):
    checkout = os.environ.get("R6_SAMPLE_PILOT_REPO")
    if not checkout:
        pytest.skip("R6 requires access to the approved sample-pilot checkout")
    files = {}
    for name in ("agent_resume.py", "test_agent_resume.py", "calc.py", "test_calc.py"):
        content = subprocess.run(
            ["git", "-C", checkout, "show", f"{PILOT_SHA}:{name}"], capture_output=True, check=True,
        ).stdout
        files[name] = content.decode("utf-8")
    path = tmp_path / "agent_resume.py"
    path.write_text(files["agent_resume.py"], encoding="utf-8")
    loader = importlib.util.spec_from_file_location("acceptance_pilot_resume", path)
    assert loader is not None and loader.loader is not None
    agent = importlib.util.module_from_spec(loader)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    loader.loader.exec_module(agent)
    return agent, files


async def wait_until_started(gate):
    async with asyncio.timeout(20):
        while not (gate / "started").exists():
            await asyncio.sleep(0.03)


async def test_r6_candidate_and_sample_pilot_acceptance(tmp_path, monkeypatch):
    agent, pilot_files = pilot_snapshot(tmp_path, monkeypatch)
    repository = tmp_path / "git"
    repository.mkdir()
    sb = Sandbox(repository)
    baseline = git(sb.dev, "rev-parse", "HEAD")
    spec = manifest("- [required] T06@1: run the pilot suite", "- [required] T07@1: verify resume",
                    baseline=baseline)
    t06 = sb.commit({**pilot_files, "runner.py": RUNNER, "TASK_MANIFEST.md": spec,
                     "TASK_COMPLETIONS.md": "# Task Completions\n- T06@1\n"})
    t07 = sb.commit({"HOLD": "", "TASK_COMPLETIONS.md": "# Task Completions\n- T06@1\n- T07@1\n"})
    tip = sb.commit({"HOLD": None, "TASKS.md": "- [x] T06\n- [x] T07\n"})
    gate = tmp_path / "gate"
    gate.mkdir()
    checkpoint_path = tmp_path / "agent" / "checkpoint.sqlite3"

    with serve_gateway() as (gateway_url, calls):
        cfg = sb.config(host="127.0.0.1", port=0, coverage_mode="enforce", max_rounds=10,
                        llm_url=gateway_url, llm_key="fixture-private-key",
                        test_timeout_sec=40, test_cmd=command(sys.executable, "-B", "runner.py", str(gate)))
        authority = Storage(cfg.data_dir)
        authority.approve_manifest(1, spec)
        with start_server(cfg) as (base, _):
            endpoint = base + "/v2/mcp"
            checkpoint = agent.Checkpoint(checkpoint_path, endpoint)
            request06 = checkpoint.prepare("T06 was prepared before the agent exited", t06,
                                           task_id="T06", manifest_revision=1)
            checkpoint = agent.Checkpoint(checkpoint_path, endpoint)
            async with agent.mcp_calls(endpoint, cfg.token) as call:
                assert (await agent.resume(checkpoint, call))["action"] == "needs_submit"
                before_send = await agent.resume(checkpoint, call, allow_submit=True)
                assert before_send["request_id"] == request06 and before_send["action"] == "ready"
                assert before_send["canonical_sha"] == t06
                await agent.acknowledge(checkpoint, call, request06)
                gap = await call("report_and_wait", {"request_id": "coverage-gap", "summary": "finish",
                                                    "commit": tip, "test_output": "client says PASS"})
                assert gap["verdict"] == "continue" and gap["assessment"] == "Missing PASS evidence for: T07"

            request07 = checkpoint.prepare("T07 client cancels its wait", t07,
                                           task_id="T07", manifest_revision=1)

            async def interrupted_wait():
                async with agent.mcp_calls(endpoint, cfg.token) as call:
                    await agent.resume(checkpoint, call, allow_submit=True)

            waiter = asyncio.create_task(interrupted_wait())
            try:
                await wait_until_started(gate)
                waiter.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiter
                restarted = agent.Checkpoint(checkpoint_path, endpoint)
                async with agent.mcp_calls(endpoint, cfg.token) as call:
                    assert (await agent.resume(restarted, call))["action"] == "wait"
            finally:
                (gate / "release").touch()
                if not waiter.done():
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)

            async with agent.mcp_calls(endpoint, cfg.token) as call:
                async with asyncio.timeout(20):
                    while (reconciled := await agent.resume(restarted, call))["action"] == "wait":
                        await asyncio.sleep(0.05)
                assert reconciled["action"] == "ready" and reconciled["canonical_sha"] == t07
                await agent.acknowledge(restarted, call, request07)

                final_id = restarted.prepare("candidate completion", tip)

                async def lose_ack(name, payload):
                    value = await call(name, payload)
                    if name == "report_and_wait":
                        assert value["verdict"] == "done"
                        raise ConnectionError("fixture drops the response after durable commit")
                    return value

                with pytest.raises(ConnectionError):
                    await agent.resume(restarted, lose_ack, allow_submit=True)

            restarted = agent.Checkpoint(checkpoint_path, endpoint)
            async with agent.mcp_calls(endpoint, cfg.token) as call:
                final = await agent.resume(restarted, call, allow_submit=True)
                assert final["request_id"] == final_id and final["result"]["verdict"] == "done"
                replayed = await call("report_and_wait", {
                    "request_id": final_id, "summary": "candidate completion", "commit": tip,
                })
                assert replayed == final["result"]
                (Path(cfg.repo_path) / "STOP").touch()
                stopped = await agent.resume(restarted, call, allow_submit=True)
                assert stopped["action"] == "stop" and stopped["result"] == final["result"]

        assert calls == [("/chat/completions", "strong")] * 3
        assert len(authority.recent(limit=-1)) == 4
        snapshot = backup(Path(cfg.data_dir), tmp_path / "snapshots")
        restored = tmp_path / "restored"
        restore(snapshot, restored)
        restored_store = Storage(restored)
        assert restored_store.recent(limit=-1) == authority.recent(limit=-1)
        snapshot_metrics = metrics(restored)
        assert snapshot_metrics["retry_yield"] == {"numerator": 1, "denominator": 1}
        assert snapshot_metrics["unknown_charges"] == 0 and snapshot_metrics["missing_usage"] == 0
        assert sum(day["charged"] for day in snapshot_metrics["utc_budget"].values()) == 3
        history = tmp_path / "history.jsonl"
        assert export_history(restored, history) == 4
        assert PRIVATE_RESPONSE not in history.read_text(encoding="utf-8")
        assert PRIVATE_RESPONSE.encode() not in restored_store.path.read_bytes()

        with start_server(replace(cfg, data_dir=str(restored))) as (base, _):
            async with mcp_session(base + "/v2") as session:
                reply = await session.call_tool("get_report_status", {"request_id": final_id})
                assert not reply.isError
                receipt = json.loads(reply.content[0].text)
                assert receipt["result"] == final["result"] and receipt["stop_active"] is True
        assert len(restored_store.recent(limit=-1)) == 4
