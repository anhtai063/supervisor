"""Worker for project activation checks, using the genuine Reviewer MCP flow."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import psycopg

from automatic_activation import AutomaticActivation
from credential_vault import Keyring
from portal_activation import ActivationError, PortalActivation
from reviewer.provider_proxy import reviewer_proxy
from reviewer.reviewer_worker import process_one_decision, run_codex_inference
from reviewer_provider import configured_provider, load_row

log = logging.getLogger(__name__)
WORKER_LOCK = 1733795877
SUPPORT_FILES = Path(__file__).resolve().parent


def local_mcp_url(url):
    pieces = urlsplit(url)
    if (pieces.scheme != "http" or pieces.hostname not in ("127.0.0.1", "::1")
            or pieces.username is not None or pieces.password is not None or not pieces.port
            or pieces.path != "/v2/mcp" or pieces.query or pieces.fragment):
        raise ValueError("automatic activation requires the local MCP v2 listener")
    return url


@asynccontextmanager
async def connect(url, credential):
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {credential.reveal()}"},
                                 timeout=30, trust_env=False) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def invoke(session, name, arguments):
    result = await session.call_tool(name, arguments)
    if result.isError or not result.content:
        raise ActivationError("MCP could not process the activation check")
    return json.loads(result.content[0].text)


async def review(automatic, project, binding, url, codex_bin, provider_models, instructions, provider=None):
    workflow, model, credentials = binding
    workflow = str(workflow)
    if provider is None and model not in provider_models:
        raise ValueError("reviewer model is not configured")
    args = {"workflow_id": workflow}
    async with connect(url, credentials["agent"]) as session:
        proof = await invoke(session, "prove_project_activation", args)
    if proof.get("action"):
        return proof["action"] in ("continue", "technical_review")

    async with connect(url, credentials["reviewer"]) as session:
        decisions = await invoke(session, "list_pending_decisions", args)
        decision = next((row for row in decisions if row["decision_id"] == proof["decision_id"]), None)
        if decision is None:
            raise ActivationError("activation decision is unavailable")
        inference = None
        if provider is None:
            model = provider_models[model]
        else:
            model = provider.for_decision(decision)

            async def inference(**kwargs):
                async with reviewer_proxy(provider, model) as base_url:
                    return await run_codex_inference(provider_base_url=base_url, **kwargs)

        if not await process_one_decision(
            session, decision, repo_path=automatic.portal.root / str(project), codex_bin=codex_bin,
            model=model, schema_path=SUPPORT_FILES / "reviewer_schema.json",
            instructions_text=instructions, workflow_id=workflow, project_id=str(project), inference=inference,
        ):
            raise ActivationError("reviewer could not submit the activation decision")
    return True


async def run(automatic, url, codex_bin, provider_models):
    instructions = (SUPPORT_FILES / "REVIEWER_INSTRUCTIONS.md").read_text(encoding="utf-8")
    dsn = automatic.portal.dsn
    with psycopg.connect(dsn, autocommit=True) as owner:
        if not owner.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]:
            raise RuntimeError("an activation worker already owns this database")
        while True:
            rows = owner.execute("""
                SELECT project_id FROM portal_automatic_activation
                WHERE state='running' ORDER BY updated_at
            """).fetchall()
            for project, in rows:
                failure = "reviewer_unavailable"
                try:
                    with owner.transaction():
                        binding = automatic.prepare_review(owner, project)
                    if binding is None:
                        continue
                    provider = configured_provider(load_row(owner), automatic.keyring)
                    accepted = await review(
                        automatic, project, binding, url, codex_bin, provider_models, instructions, provider,
                    )
                    failure = "reviewer_check_failed"
                    if not accepted:
                        raise ActivationError("reviewer declined activation")
                    with owner.transaction():
                        automatic.finish(owner, project)
                    continue
                except Exception as error:
                    log.warning("Activation check for %s failed (%s)", project, type(error).__name__)
                with owner.transaction():
                    automatic.fail(owner, project, failure)
            await asyncio.sleep(2)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    keyring = Keyring.from_env()
    models = json.loads(os.environ.get("SUPERVISOR_PORTAL_REVIEWER_PROVIDER_MODELS", "{}"))
    if (not isinstance(models, dict)
            or any(not isinstance(value, str) or not value for value in models.values())):
        raise ValueError("invalid reviewer provider model map")
    aliases = tuple(alias.strip() for alias in os.environ.get(
        "SUPERVISOR_PORTAL_REVIEWER_MODELS", "strong",
    ).split(",") if alias.strip())
    portal = PortalActivation(os.environ["SUPERVISOR_POSTGRES_DSN"], os.environ["SUPERVISOR_SETUP_ROOT"],
                              os.environ.get("SUPERVISOR_TOOL_CACHE"), (*aliases, *models), vault_keys=keyring)
    automatic = AutomaticActivation.from_file(portal, keyring, os.environ["SUPERVISOR_PORTAL_ACTIVATION_PROFILES"])
    asyncio.run(run(automatic, local_mcp_url(os.environ["SUPERVISOR_PORTAL_REVIEWER_MCP_URL"]),
                    os.environ.get("SUPERVISOR_PORTAL_REVIEWER_CODEX", "codex"), models))


if __name__ == "__main__":
    main()
