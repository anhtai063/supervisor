"""Middleware ASGI: yêu cầu header `Authorization: Bearer <token>`."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

from modules.access.domain.identity import ManagedPrincipal


class BearerAuthMiddleware:
    def __init__(self, app, *, authenticate_managed: Callable[[bytes], ManagedPrincipal | None]):
        if not callable(authenticate_managed):
            raise ValueError("a managed authenticator is required")
        self.app = app
        self._authenticate_managed = authenticate_managed

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope.get("path") == "/mcp":
            supplied = self._bearer(scope)
            if supplied:
                principal = await asyncio.to_thread(self._authenticate_managed, supplied)
                if principal is not None:
                    state = {**scope.get("state", {}), "supervisor_role": principal.role,
                             "supervisor_managed_principal": principal}
                    await self.app({**scope, "state": state}, receive, send)
                    return
        await self._reject(scope, receive, send)

    @staticmethod
    def _bearer(scope) -> bytes:
        supplied = b""
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                parts = value.split(b" ", 1)
                if supplied or len(parts) != 2 or parts[0].lower() != b"bearer":
                    return b""
                supplied = parts[1].strip()
                if not supplied:
                    return b""
        return supplied

    async def _reject(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"error": "unauthorized"}).encode()
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", b"Bearer"),
            ],
        })
        await send({"type": "http.response.body", "body": body})
