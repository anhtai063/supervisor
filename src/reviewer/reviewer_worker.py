#!/usr/bin/env python3
"""External MCP Reviewer Worker for Supervisor R7 using Codex CLI."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

log = logging.getLogger("reviewer_worker")

POLL_INTERVAL_SEC = 2.0
MAX_INFERENCE_SEC = 240.0
DEADLINE_SAFETY_SEC = 5.0
COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")

HUMAN_PO_ACTIONS = frozenset({
    "product_change",
    "scope_change",
    "budget_change",
    "permission_change",
    "security_exception",
})
ALL_ACTIONS = frozenset({
    "continue",
    "blocked",
    "request_fix",
    "technical_review",
    "split_task",
    "advance_phase",
}) | HUMAN_PO_ACTIONS

FIX_FAILURE_ACTIONS = frozenset({"continue", "request_fix", "blocked"}) | HUMAN_PO_ACTIONS
NEXT_TASK_ACTIONS = frozenset({"continue", "blocked", "technical_review", "split_task", "advance_phase"}) | HUMAN_PO_ACTIONS

SENSITIVE_ENV_KEYS = (
    "SUPERVISOR_TOKEN",
    "SUPERVISOR_DECISION_REVIEW_TOKEN",
    "SUPERVISOR_DECISION_API_KEY",
    "LLM_KEY",
    "SUPERVISOR_POSTGRES_DSN",
    "TEST_PROJECT_REGISTRY_POSTGRES_DSN",
    "SUPERVISOR_MANAGED_PROFILES",
)


def is_action_valid_for_rule(action: str, hard_rule: str) -> bool:
    if action not in ALL_ACTIONS:
        return False
    if hard_rule == "fix_failure":
        return action in FIX_FAILURE_ACTIONS
    if hard_rule == "next_task":
        return action in NEXT_TASK_ACTIONS
    return False


def stable_submission_id(decision_id: str, context_digest: str, action: str) -> str:
    digest = hashlib.sha256(f"{decision_id}:{context_digest}:{action}".encode("utf-8")).hexdigest()[:24]
    return f"rev-{digest}"


def compute_inference_timeout(expires_ms: int | float | None, now_sec: float | None = None) -> float | None:
    if expires_ms is None:
        return MAX_INFERENCE_SEC
    now = time.time() if now_sec is None else now_sec
    remaining = (float(expires_ms) / 1000.0) - now - DEADLINE_SAFETY_SEC
    if remaining <= 1.0:
        return None
    return min(MAX_INFERENCE_SEC, remaining)


def sanitized_codex_env() -> dict[str, str]:
    return {
        key: value for key, value in os.environ.items()
        if key not in SENSITIVE_ENV_KEYS and not key.startswith("SUPERVISOR_")
    }


async def _run_cmd(*args: str, input_bytes: bytes | None = None, timeout: float | None = None,
                   env: dict[str, str] | None = None) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE if input_bytes is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(input=input_bytes), timeout=timeout)
        return proc.returncode or 0, stdout, stderr
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise


async def prepare_git_snapshot(repo_path: Path, commit_sha: str, snapshot_dir: Path) -> None:
    if not COMMIT_RE.fullmatch(commit_sha):
        raise ValueError(f"Invalid commit_sha format: {commit_sha!r}")
    env = sanitized_codex_env()
    rc, _, _ = await _run_cmd("git", "-C", str(repo_path), "cat-file", "-e", f"{commit_sha}^{{commit}}", env=env)
    if rc != 0:
        rc_f, _, _ = await _run_cmd("git", "-C", str(repo_path), "fetch", "--quiet", "origin", commit_sha,
                                   timeout=30, env=env)
        if rc_f != 0:
            raise RuntimeError("git fetch failed")
    rc_a, tar_bytes, _ = await _run_cmd("git", "-C", str(repo_path), "archive", "--format=tar", commit_sha,
                                       timeout=30, env=env)
    if rc_a != 0:
        raise RuntimeError("git archive failed")
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as archive:
        archive.extractall(snapshot_dir, filter="data")


def build_prompt(decision: dict, instructions_text: str) -> str:
    ctx = decision.get("context") or {}
    safe_payload = {
        "decision_id": decision.get("decision_id"),
        "request_id": decision.get("request_id"),
        "context": ctx,
    }
    return (
        f"{instructions_text.strip()}\n\n"
        "## Pending Decision Context\n\n"
        f"```json\n{json.dumps(safe_payload, indent=2, sort_keys=True)}\n```\n\n"
        "Inspect the read-only snapshot in the current working directory and return ONLY JSON matching the output schema.\n"
    )


async def run_codex_inference(
    *,
    codex_bin: str,
    model: str,
    schema_path: Path,
    snapshot_dir: Path,
    prompt: str,
    timeout_sec: float,
    provider_base_url: str | None = None,
) -> dict:
    with tempfile.NamedTemporaryFile(prefix="codex-rev-", suffix=".json", delete=False) as tf:
        out_path = Path(tf.name)
    with ExitStack() as stack:
        stack.callback(out_path.unlink, missing_ok=True)
        env = sanitized_codex_env()
        if provider_base_url is not None:
            home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="codex-provider-")))
            env = {key: env[key] for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL") if key in env}
            env["CODEX_HOME"] = str(home)
            (home / "config.toml").write_text(
                'model_provider = "supervisor_portal"\n'
                'approval_policy = "never"\n'
                '[model_providers.supervisor_portal]\n'
                'name = "Supervisor Reviewer"\n'
                f'base_url = {json.dumps(provider_base_url)}\n'
                'wire_api = "responses"\n'
                'requires_openai_auth = false\n'
                'supports_websockets = false\n', encoding="utf-8",
            )
        rc, _, stderr = await _run_cmd(
            codex_bin,
            "exec",
            "--sandbox", "read-only",
            "--ephemeral",
            "--skip-git-repo-check",
            "--output-schema", str(schema_path),
            "-o", str(out_path),
            "-C", str(snapshot_dir),
            "-m", model,
            "-",
            input_bytes=prompt.encode("utf-8"),
            timeout=timeout_sec,
            env=env,
        )
        if rc != 0:
            raise RuntimeError(f"codex exec failed (rc={rc}): {stderr.decode(errors='replace').strip()[:300]}")
        raw = out_path.read_text(encoding="utf-8").strip()
        if not raw:
            raise RuntimeError("codex exec produced empty output")
        data = json.loads(raw)
        if not isinstance(data, dict) or "action" not in data or "reason" not in data:
            raise RuntimeError("codex exec output missing required fields")
        return data


def local_mcp_url(url: str) -> str:
    pieces = urlsplit(url)
    if (pieces.scheme != "http" or pieces.hostname not in ("127.0.0.1", "::1")
            or pieces.username is not None or pieces.password is not None or not pieces.port
            or pieces.path != "/v2/mcp" or pieces.query or pieces.fragment):
        raise ValueError("Web Admin Reviewer requires the local MCP v2 listener")
    return url


async def run_provider_inference(provider, **kwargs) -> dict:
    from reviewer.provider_proxy import reviewer_proxy

    async with reviewer_proxy(provider, kwargs["model"]) as base_url:
        return await run_codex_inference(provider_base_url=base_url, **kwargs)


def web_admin_provider_source():
    import psycopg

    from credential_vault import Keyring
    from reviewer_provider import configured_provider, load_row

    dsn = os.environ["SUPERVISOR_POSTGRES_DSN"]
    keys = Keyring.from_env()

    def load():
        with psycopg.connect(dsn, connect_timeout=5) as db:
            return configured_provider(load_row(db), keys)

    return load


async def process_one_decision(
    session: ClientSession,
    decision: dict,
    *,
    repo_path: Path,
    codex_bin: str,
    model: str,
    schema_path: Path,
    instructions_text: str,
    workflow_id: int | str = 1,
    project_id: str | None = None,
    inference=None,
) -> bool:
    decision_id = str(decision["decision_id"])
    context_digest = str(decision["context_digest"])
    ctx = decision.get("context") or {}
    hard_rule = str(ctx.get("hard_rule", ""))
    commit_sha = str(ctx.get("commit_sha", ""))
    if project_id is not None:
        encoded = json.dumps(ctx, sort_keys=True, separators=(",", ":")).encode()
        if (ctx.get("project_id") != project_id or ctx.get("workflow_id") != workflow_id
                or not re.fullmatch(r"[0-9a-f]{40}", commit_sha)
                or hashlib.sha256(encoded).hexdigest() != context_digest):
            log.warning("Rejected decision outside the configured project and workflow binding.")
            return False

    timeout_sec = compute_inference_timeout(decision.get("expires_ms"))
    if timeout_sec is None:
        log.warning("Decision %s near/past deadline; skipping without submitting fake review.", decision_id)
        return False

    snapshot_dir = Path(tempfile.mkdtemp(prefix="rev-snap-"))
    try:
        await prepare_git_snapshot(repo_path, commit_sha, snapshot_dir)
        prompt = build_prompt(decision, instructions_text)
        result = await (inference or run_codex_inference)(
            codex_bin=codex_bin,
            model=model,
            schema_path=schema_path,
            snapshot_dir=snapshot_dir,
            prompt=prompt,
            timeout_sec=timeout_sec,
        )
    except Exception as exc:
        log.error("Review failed for decision %s (%s).", decision_id, type(exc).__name__)
        return False
    finally:
        shutil.rmtree(snapshot_dir, ignore_errors=True)

    action = str(result.get("action", "")).strip()
    if not is_action_valid_for_rule(action, hard_rule):
        log.error("Invalid action %r for hard_rule=%r on decision %s; refusing submit.", action, hard_rule, decision_id)
        return False

    submission_id = stable_submission_id(decision_id, context_digest, action)
    res = await session.call_tool(
        "submit_review",
        {
            "decision_id": decision_id,
            "submission_id": submission_id,
            "context_digest": context_digest,
            "action": action,
            "workflow_id": workflow_id,
        },
    )
    if res.isError:
        err_txt = res.content[0].text if res.content else "unknown error"
        log.error("submit_review rejected for %s: %s", decision_id, err_txt)
        return False

    log.info("Submitted decision_id=%s submission_id=%s action=%s", decision_id, submission_id, action)
    return True


async def poll_workflow(args: argparse.Namespace, *, workflow_id: int | str = 1,
                        project_id: str | None = None,
                        token_env: str = "SUPERVISOR_DECISION_REVIEW_TOKEN", load_provider=None) -> None:
    token = os.environ.get(token_env, "").strip()
    if not token:
        raise RuntimeError(f"Reviewer credential is missing from {token_env}")

    instructions_text = Path(args.instructions).read_text(encoding="utf-8")
    schema_path = Path(args.schema)
    repo_path = Path(args.repo_path)

    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
        trust_env=load_provider is None,
    ) as http:
        async with streamable_http_client(args.mcp_url, http_client=http) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                log.info("Connected to %s (polling every %.1fs)", args.mcp_url, args.poll_interval)
                while True:
                    listed = await session.call_tool("list_pending_decisions", {"workflow_id": workflow_id})
                    if listed.isError:
                        log.warning("list_pending_decisions error: %s", listed.content[0].text if listed.content else "")
                    else:
                        rows = json.loads(listed.content[0].text)
                        for decision in rows:
                            model, inference = args.model, None
                            if load_provider is not None:
                                context = decision.get("context") or {}
                                if (context.get("activation_probe") is True
                                        or context.get("hard_rule") not in ("next_task", "fix_failure")):
                                    continue
                                try:
                                    provider = await asyncio.to_thread(load_provider)
                                except Exception as error:
                                    log.warning("Web Admin Reviewer provider unavailable (%s).", type(error).__name__)
                                    break
                                if provider is None:
                                    log.warning("Web Admin Reviewer provider is not configured.")
                                    break
                                model = provider.strong_model
                                inference = partial(run_provider_inference, provider)
                            await process_one_decision(
                                session,
                                decision,
                                repo_path=repo_path,
                                codex_bin=args.codex_bin,
                                model=model,
                                schema_path=schema_path,
                                instructions_text=instructions_text,
                                workflow_id=workflow_id,
                                project_id=project_id,
                                inference=inference,
                            )
                    if args.once:
                        return
                    await asyncio.sleep(args.poll_interval)


async def run_worker(args: argparse.Namespace) -> int:
    if not args.bindings:
        await poll_workflow(args)
        return 0

    load_provider = None
    if getattr(args, "web_admin_provider", False):
        local_mcp_url(args.mcp_url)
        load_provider = web_admin_provider_source()

    bindings = json.loads(Path(args.bindings).read_text(encoding="utf-8"))
    if not isinstance(bindings, list) or not bindings:
        raise ValueError("Reviewer bindings must be a non-empty list")
    configured = {}
    for item in bindings:
        project_id = str(UUID(item["project_id"]))
        workflow_id = str(UUID(item["workflow_id"]))
        token_env = item["token_env"]
        if not re.fullmatch(r"SUPERVISOR_REVIEWER_TOKEN_[A-Z0-9_]+", token_env):
            raise ValueError("Invalid reviewer credential environment variable")
        if (project_id, workflow_id) in configured:
            raise ValueError("Duplicate reviewer workflow binding")
        settings = argparse.Namespace(**vars(args))
        for key in ("repo_path", "schema", "instructions"):
            setattr(settings, key, item[key])
        if load_provider is None:
            settings.model = item["model"]
        configured[project_id, workflow_id] = (settings, token_env)
    async with asyncio.TaskGroup() as tasks:
        for (project_id, workflow_id), (settings, token_env) in configured.items():
            tasks.create_task(poll_workflow(
                settings, project_id=project_id, workflow_id=workflow_id, token_env=token_env,
                load_provider=load_provider,
            ))
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Supervisor R7 External MCP Reviewer Worker")
    parser.add_argument("--mcp-url", default=os.environ.get("SUPERVISOR_MCP_URL"), required=not os.environ.get("SUPERVISOR_MCP_URL"))
    parser.add_argument("--repo-path", default=os.environ.get("REPO_PATH", ""))
    parser.add_argument("--codex-bin", default=os.environ.get("CODEX_BIN", "codex"))
    parser.add_argument("--model", default=os.environ.get("REVIEWER_MODEL", "strong"))
    parser.add_argument("--schema", default=os.environ.get("REVIEWER_SCHEMA", ""))
    parser.add_argument("--instructions", default=os.environ.get("REVIEWER_INSTRUCTIONS", ""))
    parser.add_argument("--poll-interval", type=float, default=POLL_INTERVAL_SEC)
    parser.add_argument("--once", action="store_true", help="Exit after one poll/review cycle")
    parser.add_argument("--bindings", help="JSON file with trusted project and workflow reviewer bindings")
    parser.add_argument("--web-admin-provider", action="store_true",
                        help="Use the strong model configured in Web Admin for managed report reviews")
    args = parser.parse_args()
    if args.web_admin_provider and not args.bindings:
        parser.error("--web-admin-provider requires --bindings")
    if not args.bindings and (not args.repo_path or not args.schema or not args.instructions):
        parser.error("--repo-path, --schema, and --instructions are required")
    return asyncio.run(run_worker(args))


if __name__ == "__main__":
    sys.exit(main())
