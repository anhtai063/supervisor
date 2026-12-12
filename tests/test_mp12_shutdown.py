"""MP-12-01-A D2-c: fail-closed cancellation and process exit on managed ownership loss.

Real PostgreSQL, real Git and, for the process tests, a real `server.py` subprocess.
"""
import asyncio
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from modules.legacy.config import Config
from tests.conftest import _free_port
from tests.gitrepo import command
from tests.test_mp12_acceptance import (DSN, agent_call, build_operations, kill_lock_session, make_flow, tempfile_dir,
                                        used, wait_until)
from tests.support.mcp import mcp_session

if DSN:
    import psycopg

pytestmark = pytest.mark.skipif(not DSN, reason="A disposable PostgreSQL database is required")
SRC = Path(__file__).resolve().parents[1] / "src"
LOCK_KEY = 1733795847


@pytest.fixture
def registry():
    from modules.project.infrastructure.project_registry import ProjectRegistry
    reg = ProjectRegistry(DSN)
    reg.migrate()
    return reg


def heartbeat_script(beat):
    return (f"import time\nwhile True:\n    open({str(beat)!r}, 'w').write(str(time.time()))\n"
            "    time.sleep(0.05)\n")


def state(flow, request_id):
    with psycopg.connect(DSN) as db:
        row = db.execute("SELECT state FROM managed_report_requests WHERE project_id = %s AND request_id = %s",
                         (flow.project, request_id)).fetchone()
    return row[0] if row else None


# ------------------------------------------------------------------------ in-process

async def test_exit_handler_runs_once_after_in_flight_work_has_ended(tmp_path, registry):
    beat = tmp_path / "beat"
    flow = make_flow(tmp_path, "exit1", registry, budget=0, test_script=heartbeat_script(beat))
    flow.profile["test_timeout_sec"] = 120
    router = build_operations([flow])
    ops = router._operations
    ops._lock_check_sec = 0.05
    events = []
    router.set_exit_handler(lambda: events.append(("exit", state(flow, "r1"))))
    await ops.reconcile_startup()
    pending = asyncio.create_task(agent_call(router, flow, "r1"))
    try:
        await wait_until(lambda: beat.exists() and beat.read_text(), timeout=60)
        started = time.monotonic()
        kill_lock_session(ops)
        with pytest.raises(RuntimeError, match="lost ownership"):
            await asyncio.wait_for(pending, 30)
        await wait_until(lambda: events)
        await asyncio.sleep(0.3)
        assert events == [("exit", "interrupted")], "handler must run once, after the request was interrupted"
        assert time.monotonic() - started < 10
        ops._lose_ownership()  # a second detection must not call the handler again
        await asyncio.sleep(0.2)
        assert len(events) == 1
    finally:
        if not pending.done():
            ops._lose_ownership()
        await asyncio.gather(pending, return_exceptions=True)
        await ops.drain()


async def test_normal_drain_never_asks_the_host_to_exit(tmp_path, registry):
    flow = make_flow(tmp_path, "exit2", registry, budget=0)
    router = build_operations([flow])
    ops = router._operations
    ops._lock_check_sec = 0.02
    calls = []
    router.set_exit_handler(lambda: calls.append(1))
    await ops.reconcile_startup()
    try:
        assert json.loads(await agent_call(router, flow, "r1"))["verdict"] == "done"
    finally:
        await ops.drain()
    await asyncio.sleep(0.2)
    assert calls == [] and ops._lost is False


async def test_cancelled_drain_keeps_authority_until_committed_claim_settles(tmp_path, registry, monkeypatch):
    import threading

    flow = make_flow(tmp_path, "drain", registry, budget=0)
    router = build_operations([flow])
    store = router._operations._store
    committed, release = threading.Event(), threading.Event()
    claim = store.claim

    def claim_at_barrier(*args):
        claimed = claim(*args)
        if claimed is not None:
            committed.set()
            assert release.wait(60)
        return claimed

    monkeypatch.setattr(store, "claim", claim_at_barrier)
    await router.reconcile_startup()
    report = asyncio.create_task(agent_call(router, flow))
    try:
        await wait_until(committed.is_set, timeout=30)
        assert state(flow, "r1") == "running"
        draining = asyncio.create_task(router.drain())
        await asyncio.sleep(0)
        draining.cancel()
        with pytest.raises(asyncio.CancelledError):
            await draining
        with pytest.raises(RuntimeError, match="already has an owner"), store.acquire_runtime_owner():
            pytest.fail("a second runtime acquired ownership while the claim was still running")
        release.set()
        assert json.loads(await asyncio.wait_for(report, 60))["verdict"] == "done"
        assert state(flow, "r1") == "finalized"
    finally:
        release.set()
        await asyncio.gather(report, return_exceptions=True)
        await router.drain()
    with store.acquire_runtime_owner():
        assert not router._operations.owns_runtime()


async def test_cleanup_is_bounded_when_work_ignores_the_abort(tmp_path, registry, monkeypatch, caplog):
    import threading
    from modules.verification.application.verifier import Verifier

    flow = make_flow(tmp_path, "exit3", registry, budget=0)
    release = threading.Event()
    entered = threading.Event()
    real = Verifier.verify

    def stuck_verify(self, commit):
        entered.set()
        return release.wait(60) and real(self, commit)

    monkeypatch.setattr(Verifier, "verify", stuck_verify)
    router = build_operations([flow])
    ops = router._operations
    ops._lock_check_sec, ops._cleanup_sec = 0.05, 0.5
    calls = []
    router.set_exit_handler(lambda: calls.append(time.monotonic()))
    await ops.reconcile_startup()
    pending = asyncio.create_task(agent_call(router, flow, "r1"))
    await wait_until(entered.is_set, timeout=20)
    started = time.monotonic()
    kill_lock_session(ops)
    with caplog.at_level("ERROR", logger="supervisor.managed"):
        await wait_until(lambda: calls, timeout=10)
    assert 0.4 <= calls[0] - started < 5, "the handler waits for the grace period, not for the stuck work"
    assert "managed_runtime_cleanup_incomplete" in caplog.text
    release.set()
    with pytest.raises(RuntimeError, match="lost ownership"):
        await asyncio.wait_for(pending, 30)
    await ops.drain()


async def test_a_failing_exit_handler_is_logged_without_text_and_does_not_raise(tmp_path, registry, caplog):
    flow = make_flow(tmp_path, "exit4", registry, budget=0)
    router = build_operations([flow])
    ops = router._operations
    ops._lock_check_sec = 0.05

    def broken():
        raise RuntimeError("postgresql://secret@host/db")

    router.set_exit_handler(broken)
    await ops.reconcile_startup()
    with caplog.at_level("ERROR", logger="supervisor.managed"):
        kill_lock_session(ops)
        await wait_until(lambda: "managed_runtime_exit_handler_failed" in caplog.text)
    assert "secret" not in caplog.text
    await ops.drain()


async def test_review_wait_is_cancelled_on_loss_and_incurred_usage_is_kept(tmp_path, registry):
    flow = make_flow(tmp_path, "exit5", registry, budget=5, done=False, review_timeout=300)
    router = build_operations([flow])
    ops = router._operations
    ops._lock_check_sec = 0.05
    await ops.reconcile_startup()
    principal = router.authenticate(flow.reviewer.encode())
    pending = asyncio.create_task(agent_call(router, flow, "r1"))
    await wait_until(lambda: used(flow.project) == 1)        # verification published, review reserved and waiting
    started = time.monotonic()
    kill_lock_session(ops)
    with pytest.raises(RuntimeError, match="lost ownership"):
        await asyncio.wait_for(pending, 30)
    assert time.monotonic() - started < 10, "the 300 s review wait must be cancelled"
    assert used(flow.project) == 1, "already incurred usage is not erased"
    assert state(flow, "r1") == "interrupted"
    with pytest.raises(RuntimeError, match="lost ownership"):
        await router.list_pending_decisions(principal, flow.workflow)
    with pytest.raises(RuntimeError, match="lost ownership"):
        await router.submit_review(principal, flow.workflow, "d", "s", "0" * 64, "continue")
    await ops.drain()


# ------------------------------------------------------------------------ real process

def child_env(tmp_path, flow, profiles, port):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SUPERVISOR_")}
    env.update({
        "SUPERVISOR_TOKEN": "legacy-token", "SUPERVISOR_HOST": "127.0.0.1", "SUPERVISOR_PORT": str(port),
        "REPO_PATH": flow.sandbox.repo, "TEST_CMD": command(sys.executable, "t.py"),
        "DATA_DIR": str(tmp_path / "legacy-data"), "SUPERVISOR_POSTGRES_DSN": DSN,
        "SUPERVISOR_MANAGED_PROFILES": str(profiles), "PYTHONUNBUFFERED": "1",
    })
    (tmp_path / "legacy-data").mkdir(exist_ok=True)
    return env


def start_process(tmp_path, flow, profiles, label):
    port = _free_port()
    log = open(tmp_path / f"{label}.log", "wb")
    proc = subprocess.Popen([sys.executable, str(SRC / "backend" / "server.py")], cwd=str(SRC), stdout=log, stderr=log,
                            env=child_env(tmp_path, flow, profiles, port))
    base = f"http://127.0.0.1:{port}"
    for _ in range(150):
        if proc.poll() is not None:
            raise AssertionError(f"server exited early: {(tmp_path / f'{label}.log').read_text(errors='replace')}")
        try:
            httpx.get(base + "/", timeout=0.5)
            return proc, base
        except httpx.HTTPError:
            time.sleep(0.1)
    proc.kill()
    raise AssertionError("server did not start")


def lock_pid():
    with psycopg.connect(DSN, autocommit=True) as db:
        row = db.execute("SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND granted "
                         "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                         "AND objid = %s AND classid = 0 AND objsubid = 1", (LOCK_KEY,)).fetchone()
    return row[0] if row else None


@pytest.mark.skipif(os.name == "nt", reason="process exit codes and signals are verified on POSIX here")
async def test_lock_loss_stops_the_shared_process_with_a_nonzero_code_and_a_restart_recovers(tmp_path, registry):
    from server import EXIT_DEADLINE_SEC, EXIT_OWNERSHIP_LOST

    beat = tmp_path / "beat"
    flow = make_flow(tmp_path, "proc", registry, budget=5, test_script=heartbeat_script(beat))
    flow.profile["test_timeout_sec"] = 120
    profiles = tmp_path / "profiles.json"
    profiles.write_text(json.dumps([flow.profile]), encoding="utf-8")
    proc, base = start_process(tmp_path, flow, profiles, "first")
    args = {"request_id": "p1", "workflow_id": str(flow.workflow), "commit": flow.shas["TASK-1"],
            "summary": "s", "task_id": "TASK-1", "manifest_revision": 1}
    try:
        async def report():
            async with mcp_session(base + "/v2", token=flow.agent) as client:
                return await client.call_tool("report_and_wait", args)

        call = asyncio.create_task(report())
        await wait_until(lambda: beat.exists() and beat.read_text(), timeout=30)
        first = beat.read_text()
        await wait_until(lambda: beat.read_text() != first)
        pid = lock_pid()
        assert pid is not None
        started = time.monotonic()
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
        code = await asyncio.to_thread(proc.wait, EXIT_DEADLINE_SEC + 15)
        elapsed = time.monotonic() - started
        assert code == EXIT_OWNERSHIP_LOST == 70
        assert elapsed < EXIT_DEADLINE_SEC, f"shutdown took {elapsed:.1f}s"
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        # the one shared listener is gone: legacy, managed and admin traffic are all refused
        with pytest.raises(httpx.HTTPError):
            httpx.get(base + "/", timeout=2)
        stopped = beat.read_text()
        await asyncio.sleep(1.0)
        assert beat.read_text() == stopped, "the verification command is still running"
        assert state(flow, "p1") == "interrupted"
        assert used(flow.project) == 0
        assert list(Path(tempfile_dir()).glob("supervisor-wt-*")) == []
        log = (tmp_path / "first.log").read_text(errors="replace")
        assert "managed_runtime_ownership_lost" in log and DSN not in log
    finally:
        if proc.poll() is None:
            proc.kill()

    # Recovery: a restart takes the lock, fences the interrupted request and serves a new request ID.
    ok = make_flow(tmp_path, "proc2", registry, budget=0)
    profiles.write_text(json.dumps([ok.profile]), encoding="utf-8")
    proc, base = start_process(tmp_path, ok, profiles, "second")
    try:
        assert lock_pid() is not None
        async with mcp_session(base + "/v2", token=ok.agent) as client:
            result = await client.call_tool("report_and_wait", {
                "request_id": "again", "workflow_id": str(ok.workflow), "commit": ok.shas["TASK-1"],
                "summary": "s", "task_id": "TASK-1", "manifest_revision": 1})
        assert not result.isError and json.loads(result.content[0].text)["verdict"] == "done"
        assert proc.poll() is None
        proc.send_signal(signal.SIGTERM)
        # uvicorn re-raises the captured signal after a clean shutdown (-SIGTERM); it is never the loss code
        assert await asyncio.to_thread(proc.wait, 30) in (0, -signal.SIGTERM)
    finally:
        if proc.poll() is None:
            proc.kill()


@pytest.mark.skipif(os.name == "nt", reason="uses os._exit through a POSIX child process")
def test_watchdog_ends_the_process_even_when_shutdown_hangs(tmp_path):
    script = tmp_path / "hang.py"
    script.write_text(textwrap.dedent(f"""
        import asyncio, sys
        sys.path.insert(0, {str(SRC / "backend")!r})
        import server
        from modules.legacy.config import Config
        server.EXIT_DEADLINE_SEC = 1.5

        class Router:
            handler = None
            def authenticate(self, token): return None
            def set_exit_handler(self, handler): self.handler = handler
            async def reconcile_startup(self):
                asyncio.get_running_loop().call_later(0.3, self.handler)
            async def drain(self):
                await asyncio.sleep(3600)   # shutdown that never finishes

        config = Config(token="t", host="127.0.0.1", port={_free_port()}, data_dir={str(tmp_path / 'd')!r})
        sys.exit(server.serve(config, Router()))
    """), encoding="utf-8")
    (tmp_path / "d").mkdir()
    started = time.monotonic()
    proc = subprocess.run([sys.executable, str(script)], cwd=str(tmp_path), capture_output=True, timeout=30)
    assert proc.returncode == 70, proc.stderr.decode(errors="replace")[-500:]
    assert time.monotonic() - started < 15
