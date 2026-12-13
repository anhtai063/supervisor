import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["active", "revoked", "offline"])
async def test_existing_device_access(monkeypatch, state):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from mcp.shared.exceptions import McpError
    from mcp.types import ErrorData

    src = Path(__file__).resolve().parents[1] / "src"
    monkeypatch.syspath_prepend(str(src / "cli"))
    monkeypatch.syspath_prepend(str(src / "mcp_tool" / "connector"))
    import supervisor_cli as cli

    @asynccontextmanager
    async def session(url, token):
        if state == "offline":
            raise TimeoutError
        if state == "revoked":
            denial = McpError(ErrorData(code=-32001, message=cli.infrastructure.ACCESS_DENIED))
            raise ExceptionGroup("session", [denial])
        yield

    monkeypatch.setattr(cli.infrastructure, "session", session)
    binding = SimpleNamespace(mcp_url="https://supervisor.test/mcp", token="test")
    if state == "offline":
        with pytest.raises(TimeoutError):
            await cli.can_reuse(binding)
    else:
        assert await cli.can_reuse(binding) == (state == "active")


@pytest.mark.parametrize("outcome", ["approved", "expired", "wrong_repo"])
def test_cli_device_approval(monkeypatch, capsys, outcome):
    src = Path(__file__).resolve().parents[1] / "src"
    monkeypatch.syspath_prepend(str(src / "cli"))
    monkeypatch.syspath_prepend(str(src / "mcp_tool" / "connector"))
    import supervisor_cli as cli
    from supervisor_connector.domain import Checkout

    server = "https://supervisor.test"
    checkout = Checkout("checkout", "https://repo.test/org/repo.git")
    workflow = str(uuid4())
    requests = []
    opened = []

    def handle(request):
        payload = json.loads(request.content)
        requests.append((request.url.path, payload))
        if len(requests) == 1:
            assert request.url.path == "/api/connector/device/start"
            assert payload["git_remote"] == checkout.remote
            return httpx.Response(201)
        assert request.url.path == "/api/connector/device/poll"
        assert payload == {key: requests[0][1][key] for key in ("device_secret", "code")}
        if len(requests) == 2:
            return httpx.Response(202)
        if outcome == "expired":
            return httpx.Response(410)
        return httpx.Response(200, json={
            "git_remote": checkout.remote if outcome == "approved" else "https://repo.test/other",
            "project_id": str(uuid4()), "workflow_id": workflow,
            "mcp_url": server + "/mcp", "token": "test-only-token",
        })

    client = httpx.Client(base_url=server, transport=httpx.MockTransport(handle))
    monkeypatch.setattr(cli.httpx, "Client", lambda **_: client)
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)
    if outcome == "approved":
        assert cli.request_device_binding(checkout, server).workflow_id == workflow
    else:
        with pytest.raises(httpx.HTTPStatusError if outcome == "expired" else ValueError):
            cli.request_device_binding(checkout, server)
    assert opened == [server + "/admin/"]
    output = capsys.readouterr().out
    code = requests[0][1]["code"]
    assert len(code) == 6 and code in output
    assert requests[0][1]["device_secret"] not in output and "test-only-token" not in output
