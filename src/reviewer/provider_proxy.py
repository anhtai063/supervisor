"""Forward a single reviewer's Responses traffic without sharing its API key with Codex."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
import json
from secrets import token_urlsafe
import socket

import httpx
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route
import uvicorn


class ProxyServer(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


@asynccontextmanager
async def reviewer_proxy(provider, model):
    capability = "/" + token_urlsafe(32)
    async with httpx.AsyncClient(timeout=120, trust_env=False, follow_redirects=False) as http:
        async def responses(request):
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > 16 * 1024 * 1024:
                    return JSONResponse({"error": {"message": "Request too large"}}, status_code=413)
                body.extend(chunk)
            try:
                payload = json.loads(body)
                if not isinstance(payload, dict) or payload.get("model") != model:
                    return JSONResponse({"error": {"message": "Invalid model"}}, status_code=400)
                payload["store"] = False
                upstream = await http.send(http.build_request(
                    "POST", provider.base_url + "/responses", json=payload, headers=provider.headers,
                ), stream=True)
            except (ValueError, httpx.RequestError):
                return JSONResponse({"error": {"message": "Provider request failed"}}, status_code=502)
            if not upstream.is_success:
                status = upstream.status_code if upstream.is_client_error or upstream.is_server_error else 502
                await upstream.aclose()
                return JSONResponse({"error": {"message": "Provider request rejected"}}, status_code=status)

            async def stream():
                try:
                    async for chunk in upstream.aiter_bytes():
                        yield chunk
                finally:
                    await upstream.aclose()

            return StreamingResponse(stream(), media_type=upstream.headers.get("content-type"))

        app = Starlette(routes=[Route(capability + "/responses", responses, methods=["POST"])])
        config = uvicorn.Config(app, log_level="critical", access_log=False, lifespan="off",
                                proxy_headers=False, timeout_graceful_shutdown=1)
        server = ProxyServer(config)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if task.done():
                            task.result()
                            raise RuntimeError("Reviewer provider proxy did not start")
                        await asyncio.sleep(0.01)
                yield f"http://127.0.0.1:{listener.getsockname()[1]}{capability}"
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=5)
