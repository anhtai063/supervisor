import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import ipaddress
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading
import time
import tomllib
from unittest.mock import Mock
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP, Context
from mcp.shared.exceptions import McpError
import pytest
import uvicorn
from starlette.responses import PlainTextResponse

from mcp_tool.connector.supervisor_connector import application, infrastructure
from mcp_tool.connector.supervisor_connector.domain import Binding, Checkout, origin


def response():
    return dict(project_id=str(uuid4()), workflow_id=str(uuid4()), token=str(uuid4()),
                git_remote="https://example.test/a.git", mcp_url="https://example.test/mcp")


def test_link_rotates_and_preserves_other_config(tmp_path):
    folder = tmp_path / ".codex"
    folder.mkdir()
    path = folder / "config.toml"
    path.write_text('[mcp_servers.other]\ncommand="other"\n[mcp_servers.supervisor]\nurl="old"\n'
                    'bearer_token_env_var="LEGACY"\n')
    checkout = Checkout(str(tmp_path), "https://example.test/a")
    vault = object.__new__(infrastructure.Vault)
    vault.api = Mock()
    for _ in range(2):
        data = response()
        with infrastructure.config(tmp_path, "https://example.test") as install:
            application.link(checkout, "https://example.test/", "one-use", lambda *_: data, vault, install)
        record = vault.api.CredWrite.call_args.args[0]
        vault.api.CredRead.return_value = record
        binding = vault.load(checkout.root)
        assert binding.token == data["token"] and binding.token not in repr(binding)
        config = path.read_text()
        assert data["token"] not in config and "one-use" not in config
        servers = tomllib.loads(config)["mcp_servers"]
        assert servers["other"] == {"command": "other"}
        assert servers["supervisor"] == {"url": "old", "enabled": False, "bearer_token_env_var": "LEGACY"}
        assert servers["supervisor_connector"] == dict(command=sys.executable, tool_timeout_sec=1800,
                                                       args=["-I", "-m", "supervisor_connector", "connect"])
    assert vault.api.CredWrite.call_count == 2
    assert vault.target(checkout.root) != vault.target(checkout.root + "2")


@pytest.mark.parametrize("url", ["http://example.test", "https://a@b", "https://a/b", "https://a#fragment"])
def test_reject_untrusted_origin(url):
    with pytest.raises(ValueError):
        origin(url)


def test_exchange_refuses_redirects(monkeypatch):
    client = httpx.Client
    requests = []

    def redirect(request):
        requests.append(request)
        return httpx.Response(307, headers={"location": "https://other.test/"})

    monkeypatch.setattr(infrastructure.httpx, "Client",
                        lambda **kw: client(transport=httpx.MockTransport(redirect), **kw))
    with pytest.raises(httpx.HTTPStatusError):
        infrastructure.exchange("https://example.test", "example", "https://example.test/a")
    assert [str(request.url) for request in requests] == ["https://example.test/api/connector/exchange"]


def test_link_disables_inherited_http_server(tmp_path):
    with infrastructure.config(tmp_path, "https://example.test") as install:
        install()
    doc = tomllib.loads((tmp_path / ".codex" / "config.toml").read_text())
    assert doc["mcp_servers"]["supervisor"] == {"enabled": False, "url": "https://example.test/mcp"}


def test_link_preserves_concurrent_edits(tmp_path):
    with infrastructure.config(tmp_path, "https://example.test") as install:
        path = tmp_path / ".codex" / "config.toml"
        path.write_text("# newer")
        with pytest.raises(ValueError):
            install()
        assert path.read_text() == "# newer"


async def test_mismatched_binding_fails_before_use():
    checkout = Checkout("root", "https://example.test/a")
    data = response()
    for wrong in ({"git_remote": "https://example.test/b"}, {"mcp_url": "https://other.test/mcp"}):
        vault = Mock()
        with pytest.raises(ValueError):
            application.link(checkout, "https://example.test", "code", lambda *_: data | wrong, vault, Mock())
        vault.save.assert_not_called()
    vault.load.return_value = Binding.issue(checkout, "https://example.test", data)
    session = Mock()
    for wrong in [Checkout("other", checkout.remote), Checkout("root", "example.test/b")]:
        with pytest.raises(ValueError):
            await application.connect(wrong, vault, session, Mock())
    session.assert_not_called()
    with pytest.raises(ValueError):
        vault.load.return_value.arguments("get_report_status", {"workflow_id": str(uuid4())})


def tls_files(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (folder / "key.pem").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                       serialization.NoEncryption()))
    (folder / "cert.pem").write_bytes(cert.public_bytes(pem))


# Run from the source tree with an ephemeral test CA. The production CLI has no CA or vault overrides.
RUNNER = """
import sys, ssl, os
sys.path.insert(0, sys.argv[1])
from supervisor_connector import interface, infrastructure
from supervisor_connector.domain import Binding
original = ssl.create_default_context
ca, url = sys.argv[2:4]
def test_context(*args, **kwargs):
    return original(cafile=ca)
ssl.create_default_context = test_context
if os.name != 'nt':
    from pathlib import Path
    class TestVault:
        def load(self, root):
            return Binding(infrastructure.checkout(), '', Path(root).name, url, 'test-' + Path(root).name)
    infrastructure.Vault = TestVault
sys.argv = ['supervisor-connector', 'connect']
raise SystemExit(interface.main())
"""


@asynccontextmanager
async def desktop(folder, url):
    folder.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://example.test/" + folder.name], cwd=folder, check=True)
    checkout = Checkout(str(folder.resolve()), "https://example.test/" + folder.name)
    vault = infrastructure.Vault() if os.name == "nt" else None
    if vault:
        vault.save(Binding(checkout, str(uuid4()), folder.name, url, "test-" + folder.name))
    try:
        source = Path(infrastructure.__file__).resolve().parents[1]
        params = StdioServerParameters(command=sys.executable, cwd=str(folder),
                                       args=["-I", "-c", RUNNER, str(source), str(folder.parent / "cert.pem"), url])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=20)) as client:
                await client.initialize()
                yield client
    finally:
        if vault:
            vault.api.CredDelete(vault.target(checkout.root), vault.api.CRED_TYPE_GENERIC, 0)


async def test_concurrent_desktop_processes(tmp_path, monkeypatch):
    tls_files(tmp_path)
    service = FastMCP("fixture", stateless_http=True, json_response=True)

    @service.tool()
    async def get_report_status(request_id: str, workflow_id: str, ctx: Context) -> str:
        if ctx.request_context.request.headers["authorization"] != "Bearer test-" + workflow_id:
            raise ValueError("Wrong binding")
        return request_id + ":" + workflow_id

    @service.tool()
    async def submit_review(workflow_id: str) -> str:
        return "forbidden"

    app = service.streamable_http_app()
    revoked = threading.Event()
    denials = []
    a, b = str(uuid4()), str(uuid4())

    async def authorize(scope, receive, send):
        if (scope["type"] == "http" and revoked.is_set()
                and dict(scope["headers"]).get(b"authorization") == ("Bearer test-" + a).encode()):
            if scope["method"] == "POST":
                denials.append(scope["method"])
            await PlainTextResponse("private detail", status_code=401)(scope, receive, send)
            return
        await app(scope, receive, send)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"https://127.0.0.1:{listener.getsockname()[1]}/mcp"
        config = uvicorn.Config(authorize, ssl_certfile=str(tmp_path / "cert.pem"),
                                ssl_keyfile=str(tmp_path / "key.pem"), log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert server.started
            async with desktop(tmp_path / a, url) as first, desktop(tmp_path / b, url) as second:
                for client in (first, second):
                    tools = (await client.list_tools()).tools
                    assert [t.name for t in tools] == ["get_report_status"]
                    assert set(tools[0].inputSchema["properties"]) == {"request_id"}
                    assert (await client.call_tool("submit_review", {})).isError
                results = await asyncio.gather(*(c.call_tool("get_report_status", {"request_id": "shared"})
                                                 for c in (first, second)))
                assert [r.content[0].text for r in results] == ["shared:" + a, "shared:" + b]
                revoked.set()
                async with asyncio.timeout(5):
                    denied = await first.call_tool("get_report_status", {"request_id": "after"})
                    assert denied.isError and "private detail" not in denied.model_dump_json()
                    assert "supervisor init" in denied.content[0].text
                    allowed = await second.call_tool("get_report_status", {"request_id": "after"})
                    assert allowed.content[0].text == "after:" + b
                assert denials == ["POST"]
            context = ssl.create_default_context(cafile=tmp_path / "cert.pem")
            monkeypatch.setattr(ssl, "create_default_context", lambda *args, **kwargs: context)
            async with asyncio.timeout(5):
                try:
                    async with infrastructure.session(url, "test-" + a):
                        pytest.fail("Revoked credential initialized an MCP session")
                except* McpError as errors:
                    assert "Supervisor denied access" in repr(errors)
                    assert infrastructure.access_denied(errors)
            assert denials == ["POST", "POST"]
        finally:
            server.should_exit = True
            thread.join(5)
