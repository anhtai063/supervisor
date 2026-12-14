import contextlib
import dataclasses
import socket
import threading
import time

import httpx
import uvicorn


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def start_server(config, *, managed_router):
    """Chạy server thật trên cổng trống; config.port=0 nghĩa là tự chọn. Trả (base_url, port)."""
    from tests.bootstrap.listener import build_app

    port = config.port or free_port()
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
