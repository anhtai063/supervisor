"""Developer commands for the current Supervisor checkout."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import time
import webbrowser

import httpx
from supervisor_connector import application, infrastructure
from supervisor_connector.domain import Binding, origin, repository
import supervisor_review as review


def global_config():
    return Path(os.environ["LOCALAPPDATA"]) / "Supervisor" / "connection.json"


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError("Unexpected configuration directory")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def connect_server():
    server = origin(input("Supervisor HTTPS URL: ").strip())
    response = httpx.get(server + "/admin/", timeout=10)
    response.raise_for_status()
    save_json(global_config(), {"server": server})
    print(f"Connected to {server}. Run supervisor init from your repository.")


def save_project(binding):
    save_json(Path(binding.checkout.root) / ".codex" / "supervisor.json", {
        "git_remote": binding.checkout.remote, "project_id": binding.project_id,
        "workflow_id": binding.workflow_id, "mcp_url": binding.mcp_url,
    })


def request_device_binding(checkout, server):
    secret = secrets.token_urlsafe(32)
    with httpx.Client(base_url=server, trust_env=False, follow_redirects=False, timeout=10) as client:
        for _ in range(4):
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            proof = {"code": code, "device_secret": secret}
            response = client.post("/api/connector/device/start", json={
                **proof, "git_remote": checkout.remote, "name": socket.gethostname()[:80],
            })
            if response.status_code != 409:
                break
        response.raise_for_status()
        deadline = time.monotonic() + 300
        print(f"Device code: {code}\nOpen {server}/admin/ and approve this code for your project and workflow.",
              flush=True)
        webbrowser.open(server + "/admin/")
        while time.monotonic() < deadline:
            time.sleep(3)
            response = client.post("/api/connector/device/poll", json=proof)
            if response.status_code == 202:
                continue
            response.raise_for_status()
            return Binding.issue(checkout, server, response.json())
        raise TimeoutError("Device approval expired")


async def check_tools(tools, call):
    if not any(tool.name == "get_report_status" for tool in tools):
        raise ValueError("Missing status tool")
    result = await call("get_report_status", {"request_id": "supervisor-cli-doctor"})
    if result.isError:
        raise ValueError("Status lookup failed")
    print("Workflow reachable via MCP.")


async def can_reuse(binding):
    try:
        async with asyncio.timeout(15):
            async with infrastructure.session(binding.mcp_url, binding.token):
                return True
    except Exception as error:
        if infrastructure.access_denied(error):
            return False
        raise


async def change_review(args, checkout, vault):
    binding = vault.load(checkout.root)
    if binding.checkout != checkout:
        raise ValueError("Checkout changed")
    path = global_config().parent / "reviews" / (review.scope(binding) + ".json")
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if args.command == "status":
        print(f"Project {binding.project_id}\nWorkflow {binding.workflow_id}\nMCP {binding.mcp_url}")
        if not previous:
            return 0
    requested = getattr(args, "request_id", None) or (previous or {}).get("request_id")
    if args.command == "review" and not requested:
        print("No saved submission. Run supervisor submit or supervisor review REQUEST_ID.", file=sys.stderr)
        return 1

    def save(data):
        save_json(path, data)
        print(f"Tracking {data['request_id']} on {data['branch']}", flush=True)

    status = 1

    async def serve(tools, call):
        nonlocal status
        try:
            available = {tool.name for tool in tools}
            required = {"get_review_submission_status", "get_github_review_context"}
            if args.command == "submit":
                required.update({"get_review_settings", "submit_for_review"})
            if not required <= available:
                raise review.ReviewError("Change review is unavailable on this workflow.")
            if args.command == "submit":
                result = await review.submit(call, infrastructure, binding, args.task, previous, save, args.new)
                if not args.no_wait:
                    result = await review.wait_for_pull(call, result)
            else:
                result = await review.lookup(call, requested)
            print(await review.describe(call, binding, result))
            if (result["status"] != "unknown_request"
                    and (result.get("review") or {}).get("status") != "blocked"
                    and (result.get("merge") or {}).get("state") != "blocked"):
                status = 0
        except review.ReviewError as error:
            print(str(error), file=sys.stderr)

    async with asyncio.timeout(180):
        await application.connect_binding(checkout, binding, infrastructure.session, serve)
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(prog="supervisor")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("connect", help="Connect to a Supervisor server for this Windows user")
    commands.add_parser("init", help="Pair this checkout with the configured Supervisor")
    commands.add_parser("status", help="Show the linked project, workflow and latest CLI submission")
    submit = commands.add_parser("submit", help="Push committed HEAD to an approved task branch and request review")
    submit.add_argument("--task", help="Approved task ID when the manifest lists multiple tasks")
    submit.add_argument("--new", action="store_true", help="Request fresh evidence after a finished submission")
    submit.add_argument("--no-wait", action="store_true", help="Return immediately after MCP accepts the request")
    inspect = commands.add_parser("review", help="Check preflight and current GitHub review")
    inspect.add_argument("request_id", nargs="?", help="Defaults to the last CLI submission for this checkout")
    commands.add_parser("doctor", help="Check workflow access via MCP")
    args = parser.parse_args(argv)
    try:
        if args.command == "connect":
            connect_server()
            return 0
        checkout = infrastructure.checkout()
        vault = infrastructure.Vault()
        if args.command == "init":
            if not global_config().is_file():
                print("Run supervisor connect first.", file=sys.stderr)
                return 1
            server = origin(json.loads(global_config().read_text(encoding="utf-8"))["server"])
            if not sys.stdin.isatty():
                parser.error("init requires an interactive terminal")
            entered = input(f"Git URL [Enter to use {checkout.remote}]: ").strip()
            if entered:
                candidate = entered if "://" in entered else "https://" + entered
                try:
                    matches = repository(candidate) == repository(checkout.remote)
                except ValueError:
                    print("Enter an HTTPS Git URL or press Enter to use origin.", file=sys.stderr)
                    return 1
                if not matches:
                    print("Git URL differs from this checkout's origin.", file=sys.stderr)
                    return 1
            try:
                binding = vault.load(checkout.root)
            except Exception as error:
                if getattr(error, "winerror", None) != 1168:
                    raise
            else:
                if binding.checkout != checkout or binding.mcp_url != server + "/mcp":
                    raise ValueError("Checkout binding differs")
                if asyncio.run(can_reuse(binding)):
                    with infrastructure.config(checkout.root, server) as install:
                        install()
                    save_project(binding)
                    print(f"Already linked to workflow {binding.workflow_id}.")
                    return 0
                print("Supervisor denied access to the saved credential. Requesting device approval again.")
            with infrastructure.config(checkout.root, server) as install:
                try:
                    binding = request_device_binding(checkout, server)
                except httpx.HTTPStatusError as error:
                    print(f"Pairing request rejected (HTTP {error.response.status_code}). Check Web Admin.",
                          file=sys.stderr)
                    return 1
                except TimeoutError:
                    print("Approval expired. Run supervisor init to request a new code.", file=sys.stderr)
                    return 1
                except httpx.RequestError:
                    print("Pairing response unavailable. Check the device list in Web Admin before retrying.",
                          file=sys.stderr)
                    return 1
                vault.save(binding)
                install()
            save_project(vault.load(checkout.root))
            print("Linked. Open a new Codex Desktop chat in this checkout.")
        elif args.command in ("status", "submit", "review"):
            return asyncio.run(change_review(args, checkout, vault))
        else:
            asyncio.run(application.connect(checkout, vault, infrastructure.session, check_tools))
    except Exception as error:
        if infrastructure.access_denied(error):
            print(infrastructure.ACCESS_DENIED, file=sys.stderr)
            return 1
        if args.command == "submit":
            print("Submission not confirmed. Run supervisor review before retrying.", file=sys.stderr)
            return 1
        print(f"{args.command} failed. Check the Git checkout, pairing and device access in Web Admin.",
              file=sys.stderr)
        return 1
    return 0
