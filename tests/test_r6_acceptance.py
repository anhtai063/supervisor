"""Cross-repository acceptance with the approved pilot's own test suite."""

import asyncio
import json
import os
import subprocess
import sys

import psycopg
import pytest

from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
from tests.gitrepo import Sandbox, command, git
from tests.support.mcp import managed_server, mcp_session
from tests.test_r2_integration import restart
from tests.test_task_manifest import manifest


PILOT_SHA = "b0ed5bb0a96d9e3a9de2031524f83afb816781e3"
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


def pilot_snapshot():
    checkout = os.environ.get("R6_SAMPLE_PILOT_REPO")
    if not checkout:
        pytest.skip("R6 requires access to the approved sample-pilot checkout")
    files = {}
    for name in ("agent_resume.py", "test_agent_resume.py", "calc.py", "test_calc.py"):
        content = subprocess.run(
            ["git", "-C", checkout, "show", f"{PILOT_SHA}:{name}"], capture_output=True, check=True,
        ).stdout
        files[name] = content.decode("utf-8")
    return files


async def wait_until_started(gate):
    async with asyncio.timeout(20):
        while not (gate / "started").exists():
            await asyncio.sleep(0.03)


async def test_r6_candidate_and_sample_pilot_acceptance(tmp_path, schema_dsn):
    pilot_files = pilot_snapshot()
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
    approved = tmp_path / "approved.md"
    approved.write_text(spec, encoding="utf-8")
    store = ManagedReportStorage(schema_dsn)

    with managed_server(schema_dsn, sb, manifest_path=str(approved), max_rounds=10,
                        test_timeout_sec=40, test_cmd=command(sys.executable, "-B", "runner.py", str(gate))) as target:
        async def call(name, **payload):
            async with mcp_session(target.base, token=target.agent) as client:
                response = await client.call_tool(name, {"workflow_id": str(target.workflow), **payload})
                assert not response.isError, response.content
                return json.loads(response.content[0].text)

        async def status(key):
            return await call("get_report_status", request_id=key)

        assert (await status("T06"))["status"] == "unknown_request"
        first = await call("report_and_wait", request_id="T06", summary="prepared before agent exit",
                           commit=t06, task_id="T06", manifest_revision=1)
        assert (await status("T06"))["result"] == first
        gap = await call("report_and_wait", request_id="coverage-gap", summary="finish",
                         commit=tip, test_output="client says PASS")
        assert gap["verdict"] == "continue" and gap["assessment"] == "Missing PASS evidence for: T07"

        waiter = asyncio.create_task(call("report_and_wait", request_id="T07", summary="client cancels wait",
                                          commit=t07, task_id="T07", manifest_revision=1))
        try:
            await wait_until_started(gate)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert (await status("T07"))["status"] == "running"
        finally:
            (gate / "release").touch()
            if not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)

        async with asyncio.timeout(20):
            while (reconciled := await status("T07"))["status"] == "running":
                await asyncio.sleep(0.05)
        assert reconciled["status"] == "finalized" and reconciled["result"]["verdict"] == "continue"

        final = {"request_id": "final", "summary": "candidate completion", "commit": tip}

        async def lose_ack():
            result = await call("report_and_wait", **final)
            assert result["verdict"] == "done"
            raise ConnectionError("fixture drops the response after durable commit")

        with pytest.raises(ConnectionError):
            await lose_ack()
        receipt = await status("final")
        assert receipt["result"]["verdict"] == "done"
        assert await call("report_and_wait", **final) == receipt["result"]
        assert store.set_stop(target.project, target.workflow, True)
        assert (await status("final"))["stop_active"] is True

    with restart(schema_dsn, target) as (base, _):
        async with mcp_session(base, token=target.agent) as client:
            reply = await client.call_tool("get_report_status", {
                "workflow_id": str(target.workflow), "request_id": "final",
            })
            assert not reply.isError
            stored = json.loads(reply.content[0].text)
            assert stored["result"] == receipt["result"] and stored["stop_active"] is True
    with psycopg.connect(schema_dsn) as db:
        rows = db.execute(
            "SELECT request_id, evidence->>'commit_oid' FROM managed_report_requests "
            "WHERE project_id=%s AND workflow_id=%s AND state='finalized'",
            (target.project, target.workflow),
        ).fetchall()
        assert dict(rows) == {"T06": t06, "T07": t07, "coverage-gap": None, "final": None}
