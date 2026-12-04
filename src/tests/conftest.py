import contextlib
import dataclasses
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from config import Config
from server import build_app

TOKEN = "test-token-123"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def start_server(config: Config):
    """Chạy server thật trên cổng trống; config.port=0 nghĩa là tự chọn. Trả (base_url, port)."""
    port = config.port or _free_port()
    config = dataclasses.replace(config, port=port)
    srv = uvicorn.Server(
        uvicorn.Config(build_app(config), host=config.host, port=port, log_level="warning")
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
        t.join(timeout=5)


@pytest.fixture(scope="session")
def server_url():
    with start_server(Config(token=TOKEN, host="127.0.0.1", port=0)) as (base, _):
        yield base
