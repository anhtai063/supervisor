import time
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from tests.conftest import TOKEN


@asynccontextmanager
async def mcp_session(base_url: str, *, token: str = TOKEN):
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=30
    ) as http:
        async with streamable_http_client(base_url + "/mcp", http_client=http) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                yield s


async def test_lists_ping_tool(server_url):
    async with mcp_session(server_url) as s:
        assert {t.name for t in (await s.list_tools()).tools} == {"ping", "report_and_wait"}


async def test_ping_returns_pong(server_url):
    async with mcp_session(server_url) as s:
        res = await s.call_tool("ping", {})
        assert res.content[0].text == "pong"


async def test_ping_sleep(server_url):
    async with mcp_session(server_url) as s:
        t0 = time.monotonic()
        res = await s.call_tool("ping", {"sleep_seconds": 2})
        assert time.monotonic() - t0 >= 1.9
        assert res.content[0].text == "pong"


async def test_ping_rejects_negative(server_url):
    async with mcp_session(server_url) as s:
        res = await s.call_tool("ping", {"sleep_seconds": -1})
        assert res.isError
        assert "[0, 300]" in res.content[0].text


async def test_ping_rejects_above_max(server_url):
    async with mcp_session(server_url) as s:
        res = await s.call_tool("ping", {"sleep_seconds": 301})
        assert res.isError
        assert "301" in res.content[0].text


async def test_ping_boundaries_accepted(server_url):
    async with mcp_session(server_url) as s:
        res = await s.call_tool("ping", {"sleep_seconds": 0})
        assert not res.isError and res.content[0].text == "pong"
