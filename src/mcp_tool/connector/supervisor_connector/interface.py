"""Console composition root and MCP stdio interface."""
import argparse
import asyncio
import getpass
import logging
import sys

from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent

from . import application, infrastructure
from .domain import origin


async def serve(tools, call):
    server = Server("supervisor")

    @server.list_tools()
    async def list_tools():
        return tools

    @server.call_tool()
    async def call_tool(name, arguments):
        try:
            return await call(name, arguments)
        except Exception as error:
            if infrastructure.access_denied(error):
                return CallToolResult(isError=True, content=[
                    TextContent(type="text", text=infrastructure.ACCESS_DENIED)
                ])
            return CallToolResult(isError=True, content=[
                TextContent(type="text", text="Supervisor call failed. Check request status before retrying.")
            ])

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(prog="supervisor-connector", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("link", allow_abbrev=False).add_argument("--server", required=True)
    commands.add_parser("connect")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        checkout = infrastructure.checkout()
        vault = infrastructure.Vault()
        if args.command == "link":
            if not sys.stdin.isatty():
                raise ValueError("Interactive terminal required")
            with infrastructure.config(checkout.root, origin(args.server)) as install:
                application.link(checkout, args.server, getpass.getpass("One-use code: "),
                                 infrastructure.exchange, vault, install)
            print("Supervisor linked. Reopen the project in Codex.")
        else:
            asyncio.run(application.connect(checkout, vault, infrastructure.session, serve))
        return 0
    except Exception as error:
        if infrastructure.access_denied(error):
            print(infrastructure.ACCESS_DENIED, file=sys.stderr)
            return 1
        if args.command == "link":
            print("Link failed. Check the repository root, HTTPS origin, server and write access to .codex. "
                  "If a new device appears in Web Admin, revoke it. Pair again with a fresh code.",
                  file=sys.stderr)
        else:
            print("Supervisor unavailable. Check the linked repository root, origin and server.", file=sys.stderr)
        return 1
