import contextlib
import dataclasses
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from modules.legacy.config import Config
from server import build_app

TOKEN = "test-token-123"


def _clear_runtime_config(monkeypatch):
    names = {
        "REPO_PATH", "BUILD_CMD", "TEST_CMD", "TEST_TIMEOUT_SEC", "DATA_DIR",
        "MAX_ROUNDS", "MAX_SAME_ERROR", "DAILY_STRONG_BUDGET", "NOTIFY_URL",
    }
    for name in os.environ.copy():
        if name in names or name.startswith(("SUPERVISOR_", "LLM_")):
            monkeypatch.delenv(name)


@pytest.fixture(scope="session", autouse=True)
def isolate_session_config():
    # Session fixtures can build a server before function fixtures run.
    with pytest.MonkeyPatch.context() as patch:
        _clear_runtime_config(patch)
        yield


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch, tmp_path):
    _clear_runtime_config(monkeypatch)
    monkeypatch.chdir(tmp_path)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def start_server(config: Config, *, managed_router=None):
    """Chạy server thật trên cổng trống; config.port=0 nghĩa là tự chọn. Trả (base_url, port)."""
    port = config.port or _free_port()
    config = dataclasses.replace(config, port=port)
    srv = uvicorn.Server(
        uvicorn.Config(build_app(config, managed_router=managed_router), host=config.host, port=port, log_level="warning",
                       timeout_graceful_shutdown=3)
    )
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(base + "/", timeout=0.5)
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    try:
        yield base, port
    finally:
        srv.should_exit = True
        t.join(timeout=15)
        assert not t.is_alive(), "test server did not finish shutting down"


@pytest.fixture(scope="session")
def server_url(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("transport-server-data")
    with start_server(Config(token=TOKEN, host="127.0.0.1", port=0,
                             data_dir=str(data_dir))) as (base, _):
        yield base
