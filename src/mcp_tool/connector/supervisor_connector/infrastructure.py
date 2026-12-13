"""Local Git, project configuration, Credential Manager and HTTPS adapters."""
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import tomlkit

from .domain import Binding, Checkout, repository


def _git(*args, timeout=10):
    root = Path.cwd().resolve(strict=True)
    git = shutil.which("git", path=os.environ["PATH"])
    if not git or Path(git).resolve().is_relative_to(root):
        raise ValueError("Install Git outside the project")

    return subprocess.check_output(
        [git, *args], env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
        stderr=subprocess.DEVNULL, encoding="utf-8", timeout=timeout,
    ).rstrip("\r\n")


def checkout():
    root = Path.cwd().resolve(strict=True)
    if Path(_git("rev-parse", "--show-toplevel")).resolve(strict=True) != root:
        raise ValueError("Run from repository root")
    remote = _git("remote", "get-url", "--all", "origin")
    repository(remote)
    return Checkout(str(root), remote)


def head():
    return _git("rev-parse", "--verify", "HEAD^{commit}")


def release_parent_matches(linked, sha, target, main):
    """Compare the actual commit's sole parent with both remote tips, including Direct mode."""
    if checkout() != linked:
        raise ValueError("Checkout changed")
    parents = _git("--no-replace-objects", "show", "--no-patch", "--format=%P", sha).split()
    if len(parents) != 1:
        return False
    refs = sorted({"refs/heads/" + target, "refs/heads/" + main})
    for ref in refs:
        _git("check-ref-format", ref)
    observed = _git("ls-remote", "--refs", "origin", *refs, timeout=30)
    return set(observed.splitlines()) == {parents[0] + "\t" + ref for ref in refs}


def push_task(linked, branch, sha):
    """Publish one immutable commit without changing the local branch or its upstream."""
    if checkout() != linked or head() != sha or _git("remote", "get-url", "--push", "--all", "origin") != linked.remote:
        raise ValueError("Checkout, commit or push remote changed")
    ref = "refs/heads/" + branch
    _git("check-ref-format", ref)

    def tip():
        return _git("ls-remote", "--refs", "origin", ref, timeout=30)

    expected = sha + "\t" + ref
    current = tip()
    if current == expected:
        return
    if current:
        raise ValueError("Task branch already exists with a different commit")
    _git("-c", "remote.origin.mirror=false", "push", "--no-follow-tags", "--recurse-submodules=no",
         "origin", sha + ":" + ref, timeout=90)
    if tip() != expected:
        raise ValueError("Remote branch changed during push")


class Vault:
    def __init__(self):
        import win32cred
        self.api = win32cred

    @staticmethod
    def target(root):
        return "Supervisor/Desktop/" + hashlib.sha256(root.encode()).hexdigest()

    def save(self, binding):
        self.api.CredWrite({
            "Type": self.api.CRED_TYPE_GENERIC,
            "TargetName": self.target(binding.checkout.root),
            "UserName": binding.project_id,
            "CredentialBlob": json.dumps(asdict(binding), ensure_ascii=False),
            "Persist": self.api.CRED_PERSIST_LOCAL_MACHINE,
        }, 0)

    def load(self, root):
        record = self.api.CredRead(self.target(root), self.api.CRED_TYPE_GENERIC, 0)
        blob = record["CredentialBlob"]
        data = json.loads(blob.decode("utf-16-le") if isinstance(blob, bytes) else blob)
        data["checkout"] = Checkout(**data["checkout"])
        return Binding(**data)


@contextmanager
def config(root, server):
    directory = Path(root) / ".codex"
    directory.mkdir(exist_ok=True)
    path = directory / "config.toml"
    if directory.resolve() != directory or path.is_symlink():
        raise ValueError("Expected local configuration")
    previous = path.read_bytes() if path.exists() else None
    doc = tomlkit.parse((previous or b"").decode("utf-8"))
    if "mcp_servers" not in doc:
        doc["mcp_servers"] = tomlkit.table()
    servers = doc["mcp_servers"]
    if "supervisor" not in servers:
        # A standalone disabled entry still needs a transport when no global config exists.
        servers["supervisor"] = {"url": server + "/mcp", "enabled": False}
    elif "url" in servers["supervisor"]:
        servers["supervisor"]["enabled"] = False
    servers["supervisor_connector"] = {
        "command": sys.executable,
        "args": ["-I", "-m", "supervisor_connector", "connect"],
        "tool_timeout_sec": 1800,
    }
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
        stage = Path(temp.name)
    try:
        stage.write_bytes(tomlkit.dumps(doc).encode("utf-8"))

        def install():
            if (path.read_bytes() if path.exists() else None) != previous:
                raise ValueError("Configuration changed during linking")
            stage.replace(path)

        yield install
    finally:
        stage.unlink(missing_ok=True)


def exchange(server, code, remote):
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=30) as http:
        response = http.post(server + "/api/connector/exchange", json={"code": code, "git_remote": remote})
        response.raise_for_status()
        return response.json()


ACCESS_DENIED = "Supervisor denied access. Your credential may have been revoked. Run supervisor init in this repository."


def access_denied(error):
    from mcp.shared.exceptions import McpError

    if isinstance(error, BaseExceptionGroup):
        return all(access_denied(item) for item in error.exceptions)
    return isinstance(error, McpError) and error.error.code == -32001 and error.error.message == ACCESS_DENIED


class SupervisorTransport(httpx.AsyncHTTPTransport):
    async def handle_async_request(self, request):
        response = await super().handle_async_request(request)
        if request.method != "POST" or response.status_code not in (401, 403):
            return response
        # Streamable HTTP delivers transport exceptions without an RPC id.
        # Match the denial to the waiting request, never retry or forward the HTTP body.
        message = json.loads(request.content)
        if "id" not in message:
            return response
        await response.aclose()
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": message["id"],
            "error": {"code": -32001, "message": ACCESS_DENIED},
        })


@asynccontextmanager
async def session(url, token):
    async def verify_endpoint(request):
        if request.url != httpx.URL(url) or request.url.scheme != "https":
            raise ValueError("Unexpected transport endpoint")

    async with httpx.AsyncClient(
        transport=SupervisorTransport(trust_env=False),
        headers={"Authorization": "Bearer " + token}, timeout=1800, trust_env=False,
        follow_redirects=False, event_hooks={"request": [verify_endpoint]},
    ) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(minutes=30)) as client:
                await client.initialize()
                yield client
