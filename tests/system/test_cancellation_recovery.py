import asyncio
import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

import pytest

from uuid import uuid4

from tests.support.workflow import runtime


async def test_waiter_cancellation_does_not_cancel_execution(runtime):
    started, release = Event(), Event()
    passed = runtime.verifier.verify.return_value

    def wait(commit):
        started.set()
        assert release.wait(10)
        return passed

    runtime.verifier.verify.side_effect = wait
    ops = runtime.operations()
    waiter = asyncio.create_task(runtime.report(ops, "disconnect"))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
    finally:
        release.set()
        await ops.drain()
    reply = await runtime.report(runtime.operations(), "disconnect")
    assert reply["verdict"] == "continue"
    assert runtime.verifier.verify.call_count == 1


async def test_startup_fences_ambiguous_requests_and_preserves_stop(runtime):
    store, scope = runtime.store, runtime.scope
    claim = runtime.claim("ambiguous")
    store.register(*scope, "unstarted", "a" * 64)
    store.set_stop(*scope, True)
    with store.acquire_runtime_owner():
        with pytest.raises(RuntimeError, match="already has an owner"):
            store.acquire_runtime_owner()
        assert store.reconcile_startup() == 1
        assert store.reconcile_startup() == 0
    assert not store.finalize(claim, {"verdict": "continue"})
    assert store.status(*scope, "ambiguous").state == "interrupted"
    assert store.status(*scope, "unstarted").state == "queued"
    assert (await runtime.report(runtime.operations(), "stop"))["verdict"] == "blocked"
    runtime.verifier.verify.assert_not_called()
    store.set_stop(*scope, False)
    assert store.claim(*scope, "ambiguous", uuid4()) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object integration")
@pytest.mark.parametrize("crash", [False, True])
def test_windows_descendants_stop_after_timeout_or_supervisor_exit(tmp_path, crash):
    marker = tmp_path / "descendant.pid"
    child = "import time; time.sleep(60)"
    code = (
        "import pathlib, subprocess, sys, time;"
        f"p = subprocess.Popen([sys.executable, '-c', {child!r}]);"
        f"pathlib.Path({str(marker)!r}).write_text(str(p.pid));"
        "time.sleep(60)"
    )
    command = [sys.executable, "-c", code]
    if crash:
        source = str(Path(__file__).resolve().parents[2] / "src" / "backend")
        driver = (
            "import os, sys, tempfile, time; from pathlib import Path;"
            f"sys.path.insert(0, {source!r}); from modules.verification.infrastructure.windows_job import launch\n"
            "with tempfile.TemporaryFile() as out:\n"
            f"  with launch({command!r}, cwd=None, env=os.environ, out=out):\n"
            f"    while not Path({str(marker)!r}).exists(): time.sleep(0.01)\n"
            "    os._exit(17)\n"
        )
        assert subprocess.run([sys.executable, "-c", driver], timeout=10).returncode == 17
    else:
        from modules.verification.testing.verifier import Verifier
        from modules.verification.testing.execution import build_process_execution

        result = Verifier("", "", "", 3,
                          execution_factory=build_process_execution)._run(command, None, 3, dict(os.environ))
        assert result.timed_out

    deadline = time.monotonic() + 3
    while not marker.read_text() and time.monotonic() < deadline:
        time.sleep(0.01)
    pid = int(marker.read_text())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        try:
            assert kernel.WaitForSingleObject(handle, 5000) == 0
        finally:
            kernel.CloseHandle(handle)
    else:
        assert ctypes.get_last_error() == 87  # PID no longer exists
