import asyncio
import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

import pytest

from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.legacy.runtime_owner import runtime_owner
from modules.legacy.storage import StorageError
from modules.verification.application.verifier import Verifier, VerifyResult


class WaitingVerifier:
    def __init__(self):
        self.started = Event()
        self.release = Event()

    def verify(self, commit):
        self.started.set()
        if not self.release.wait(10):
            raise TimeoutError
        return VerifyResult(status="pass", tasks_md="")


async def test_waiter_cancellation_does_not_cancel_execution(tmp_path):
    verifier = WaitingVerifier()
    engine = Engine(Config(token="token", data_dir=str(tmp_path)), verifier)
    args = ("disconnect", "report", "a" * 40)
    waiter = asyncio.create_task(engine.report_and_wait_v2(*args))
    try:
        assert await asyncio.to_thread(verifier.started.wait, 5)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
    finally:
        verifier.release.set()
        await engine.drain()
    response = await engine.report_and_wait_v2(*args)
    assert '"verdict": "done"' in response
    assert len(engine.storage.recent()) == 1


async def test_startup_fences_ambiguous_requests_and_preserves_stop(tmp_path):
    store_dir = tmp_path / "data"
    (tmp_path / "STOP").touch()
    cfg = Config(token="token", data_dir=str(store_dir), repo_path=str(tmp_path))
    verifier = WaitingVerifier()
    engine = Engine(cfg, verifier)
    store = engine.storage
    fingerprint = "a" * 64
    store.register_request("ambiguous", fingerprint, executable=("a" * 40, False))
    claim = store.claim_request("ambiguous", "dead-worker")
    assert claim is not None
    store.register_request("unstarted", fingerprint, executable=("a" * 40, False))
    with runtime_owner(store_dir):
        with pytest.raises(StorageError, match="already owns"):
            with runtime_owner(store_dir):
                pytest.fail("opened an already owned authority")
        store.reconcile_startup()
        store.reconcile_startup()
    assert not store.reconcile_claim(claim)
    assert store.register_request("ambiguous", fingerprint).state == "reconcile"
    assert store.claim_request("ambiguous", "new-worker") is None
    assert store.register_request("unstarted", fingerprint).state == "registered"
    assert '"verdict": "blocked"' in await engine.report_and_wait_v2("stop", "ready", "a" * 40)
    assert not verifier.started.is_set()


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
        source = str(Path(__file__).resolve().parents[1] / "src" / "backend")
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
        result = Verifier("", "", "", 3)._run(command, None, 3, dict(os.environ))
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
