"""Middleware ASGI: yêu cầu header `Authorization: Bearer <token>`."""
from __future__ import annotations

import asyncio
import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ManagedPrincipal:
    role: Literal["agent", "reviewer"]
    project_id: UUID
    token_digest: bytes


class BearerAuthMiddleware:
    def __init__(self, app, token: str, *, review_token: str = "",
                 authenticate_managed: Callable[[bytes], ManagedPrincipal | None] | None = None):
        if not token:
            raise ValueError("token rỗng: từ chối khởi tạo middleware không bảo vệ")
        self.app = app
        self._token = token.encode()
        self._review_token = review_token.encode()
        self._authenticate_managed = authenticate_managed

    async def __call__(self, scope, receive, send):
        # lifespan phải đi qua để FastMCP khởi tạo session manager
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http":
            supplied = self._bearer(scope)
            role = self._role(scope, supplied)
            principal = None
            if (role is None and supplied and self._authenticate_managed is not None
                    and scope.get("path") == "/v2/mcp"):
                principal = await asyncio.to_thread(self._authenticate_managed, supplied)
                if principal is not None:
                    role = principal.role
            if role is not None:
                state = {**scope.get("state", {}), "supervisor_role": role,
                         "supervisor_managed_principal": principal}
                await self.app({**scope, "state": state}, receive, send)
                return
        await self._reject(scope, receive, send)

    def _authorized(self, scope) -> bool:
        return self._role(scope) is not None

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

    def _role(self, scope, supplied: bytes | None = None) -> str | None:
        if supplied is None:
            supplied = self._bearer(scope)
        if hmac.compare_digest(supplied, self._token):
            return "agent"
        if (self._review_token and scope.get("path") == "/v2/mcp" and
                hmac.compare_digest(supplied, self._review_token)):
            return "reviewer"
        return None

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
