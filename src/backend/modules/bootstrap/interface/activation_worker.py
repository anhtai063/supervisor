"""Drive managed onboarding proofs from a separate, PostgreSQL-fenced service."""
import argparse
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from functools import partial
import json
import logging
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import psycopg

from modules.access.infrastructure.reviewer_provider import configured_provider, load_row
from modules.bootstrap.infrastructure.managed_runtime import format_activation_status
from modules.bootstrap.infrastructure.portal_verifier import portal_verifier
from modules.bootstrap.infrastructure.reviewer_provider_proxy import reviewer_proxy
from modules.bootstrap.infrastructure.reviewer_settings import allowed_reviewer_origins
from modules.bootstrap.infrastructure.vault_config import load_vault_keys
from modules.onboarding.application.automatic_activation import AutomaticActivation
from modules.onboarding.domain.activation import ActivationError
from modules.onboarding.infrastructure.automatic_activation import AutomaticActivationStorage, load_activation_profiles
from modules.onboarding.infrastructure.portal_activation import PortalActivation
from modules.onboarding.infrastructure.setup_jobs import enqueue


log = logging.getLogger(__name__)
WORKER_LOCK = 1733795877
SOURCE = Path(__file__).resolve().parents[4]
REVIEWER_ENV = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
                "CODEX_HOME")


def local_mcp_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1")
            or parts.username is not None or parts.password is not None or not parts.port
            or parts.path != "/mcp" or parts.query or parts.fragment):
        raise ValueError("automatic activation requires the local /mcp listener")
    return url


@asynccontextmanager
async def connect(url, credential):
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + credential.reveal()}, timeout=30, trust_env=False,
    ) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=30)) as session:
                await session.initialize()
                yield session


async def submit_review(request):
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "mcp_tool.reviewer.activation_client",
        cwd=SOURCE, env={key: os.environ[key] for key in REVIEWER_ENV if key in os.environ},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        with suppress(BrokenPipeError, ConnectionResetError):
            child.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            await child.stdin.drain()
        return await child.wait() == 0
    finally:
        # EOF tells the child to cancel its active task and reap Git/Codex before it exits.
        child.stdin.close()
        if child.returncode is None:
            try:
                await asyncio.wait_for(child.wait(), 15)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    child.kill()
                await child.wait()


async def review(automatic, project, binding, url, codex_bin, provider_models, provider):
    workflow, model, credentials = binding
    if provider is None and model not in provider_models:
        raise ActivationError("reviewer model is not configured")
    workflow = str(workflow)
    async with connect(url, credentials["agent"]) as session:
        result = await session.call_tool("prove_project_activation", {"workflow_id": workflow})
        if result.isError or not result.content:
            raise ActivationError("MCP could not process the activation check")
        proof = json.loads(result.content[0].text)
    if proof.get("action"):
        return proof["action"] in ("continue", "technical_review")
    request = {
        "mcp_url": url, "token": credentials["reviewer"].reveal(), "workflow_id": workflow,
        "decision_id": proof["decision_id"], "project_id": str(project), "codex_bin": codex_bin,
        "repo_path": str(automatic.portal.root / str(project)),
    }
    if provider is None:
        accepted = await submit_review({**request, "model": provider_models[model], "provider_proxy": None})
    else:
        async with reviewer_proxy(provider, provider.cheap_model) as address:
            accepted = await submit_review({**request, "model": provider.cheap_model, "provider_proxy": address})
    if not accepted:
        raise ActivationError("reviewer could not submit the activation decision")
    return True


async def run(automatic, url, codex_bin, provider_models, allowed_origins):
    with psycopg.connect(automatic.portal.dsn, autocommit=True) as owner:
        if not owner.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]:
            raise RuntimeError("an activation worker already owns this database")
        while True:
            for project in automatic.storage.running_projects(owner):
                failure = "reviewer_unavailable"
                try:
                    with owner.transaction():
                        binding = automatic.prepare_review(owner, project)
                    if binding is None:
                        continue
                    provider = configured_provider(load_row(owner), automatic.keyring, allowed_origins)
                    accepted = await review(automatic, project, binding, url, codex_bin, provider_models, provider)
                    failure = "reviewer_check_failed"
                    if not accepted:
                        raise ActivationError("reviewer declined activation")
                    with owner.transaction():
                        automatic.finish(owner, project)
                    continue
                except psycopg.Error:
                    raise
                except Exception as exc:
                    log.warning("Activation check for %s failed (%s)", project, type(exc).__name__)
                with owner.transaction():
                    automatic.fail(owner, project, failure)
            await asyncio.sleep(2)


async def poll_managed(binding, *, dsn, keyring, allowed_origins, url, codex_bin, once, interval):
    while True:
        try:
            with psycopg.connect(dsn, autocommit=True) as conn:
                provider = configured_provider(load_row(conn), keyring, allowed_origins)
            if provider is not None:
                async with reviewer_proxy(provider, provider.strong_model) as address:
                    accepted = await submit_review({
                        **binding, "mcp_url": url, "codex_bin": codex_bin,
                        "model": provider.strong_model, "provider_proxy": address,
                    })
                    if not accepted:
                        log.warning("Managed Reviewer did not complete its MCP polling cycle")
            else:
                log.warning("Web Admin Reviewer provider is not configured")
        except Exception as exc:
            log.warning("Managed Reviewer poll failed (%s)", type(exc).__name__)
        if once:
            return
        await asyncio.sleep(interval)


async def run_managed(args, keyring):
    bindings = json.loads(Path(args.bindings).read_text(encoding="utf-8"))
    if not isinstance(bindings, list) or not bindings:
        raise ValueError("Reviewer bindings must be a non-empty list")
    configured = {}
    for item in bindings:
        key = str(UUID(item["project_id"])), str(UUID(item["workflow_id"]))
        token_env = item["token_env"]
        if not re.fullmatch(r"SUPERVISOR_REVIEWER_TOKEN_[A-Z0-9_]+", token_env) or key in configured:
            raise ValueError("Invalid or duplicate reviewer binding")
        configured[key] = {
            "project_id": key[0], "workflow_id": key[1], "token": os.environ[token_env],
            **{name: str(Path(item[name]).resolve()) for name in ("repo_path", "schema", "instructions")},
        }
    options = {
        "dsn": os.environ["SUPERVISOR_POSTGRES_DSN"], "keyring": keyring,
        "allowed_origins": allowed_reviewer_origins(os.environ),
        "url": local_mcp_url(args.mcp_url or os.environ["SUPERVISOR_MCP_URL"]),
        "codex_bin": args.codex_bin, "once": args.once, "interval": args.poll_interval,
    }
    async with asyncio.TaskGroup() as group:
        for binding in configured.values():
            group.create_task(poll_managed(binding, **options))


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings", help="Drive ordinary managed reviews using the Web Admin provider")
    parser.add_argument("--mcp-url")
    parser.add_argument("--codex-bin", default=os.environ.get("CODEX_BIN", "codex"))
    parser.add_argument("--poll-interval", type=float, default=2)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    keyring = load_vault_keys(os.environ)
    if args.bindings:
        asyncio.run(run_managed(args, keyring))
        return
    profiles = load_activation_profiles(os.environ["SUPERVISOR_PORTAL_ACTIVATION_PROFILES"])
    provider_models = json.loads(os.environ.get("SUPERVISOR_PORTAL_REVIEWER_PROVIDER_MODELS", "{}"))
    if (not isinstance(provider_models, dict)
            or any(not isinstance(value, str) or not value for value in provider_models.values())):
        raise ValueError("invalid reviewer provider model map")
    aliases = tuple(alias.strip() for alias in os.environ.get(
        "SUPERVISOR_PORTAL_REVIEWER_MODELS", "strong",
    ).split(",") if alias.strip())
    portal = PortalActivation(
        os.environ["SUPERVISOR_POSTGRES_DSN"], os.environ["SUPERVISOR_SETUP_ROOT"],
        os.environ.get("SUPERVISOR_TOOL_CACHE"), (*aliases, *provider_models), vault_keys=keyring,
        verifier_factory=portal_verifier, format_status=format_activation_status,
    )
    automatic = AutomaticActivation(
        portal, keyring, profiles, storage=AutomaticActivationStorage(), enqueue_job=partial(enqueue, env=os.environ),
    )
    asyncio.run(run(
        automatic, local_mcp_url(os.environ["SUPERVISOR_PORTAL_REVIEWER_MCP_URL"]),
        os.environ.get("SUPERVISOR_PORTAL_REVIEWER_CODEX", "codex"), provider_models, allowed_reviewer_origins(os.environ),
    ))


if __name__ == "__main__":
    main()
