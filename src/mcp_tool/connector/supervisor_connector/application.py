"""Link and connect use cases. Each invocation owns its own session."""
from .domain import AGENT_TOOLS, Binding, origin


def link(checkout, server, code, exchange, vault, install):
    server = origin(server)
    binding = Binding.issue(checkout, server, exchange(server, code, checkout.remote))
    vault.save(binding)
    install()


async def connect(checkout, vault, session, serve):
    await connect_binding(checkout, vault.load(checkout.root), session, serve)


async def connect_binding(checkout, binding, session, serve):
    if binding.checkout != checkout:
        raise ValueError("Project changed")
    async with session(binding.mcp_url, binding.token) as client:
        tools = {}
        for tool in (await client.list_tools()).tools:
            schema = tool.inputSchema
            if tool.name in AGENT_TOOLS and "workflow_id" in schema.get("required", []):
                tools[tool.name] = tool.model_copy(update={"inputSchema": {
                    **schema,
                    "properties": {k: v for k, v in schema["properties"].items() if k != "workflow_id"},
                    "required": [k for k in schema["required"] if k != "workflow_id"],
                }})

        async def call(name, arguments):
            if name not in tools:
                raise ValueError("Tool unavailable")
            result = await client.call_tool(name, binding.arguments(name, arguments))
            if binding.token in result.model_dump_json():
                raise ValueError("Unsafe response")
            return result

        if not tools or any(binding.token in t.model_dump_json() for t in tools.values()):
            raise ValueError("No safe tools available")
        await serve(list(tools.values()), call)
