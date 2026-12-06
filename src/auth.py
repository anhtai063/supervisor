"""Middleware ASGI: yêu cầu header `Authorization: Bearer <token>`."""
from __future__ import annotations

import hmac
import json


class BearerAuthMiddleware:
    def __init__(self, app, token: str, *, review_token: str = ""):
        if not token:
            raise ValueError("token rỗng: từ chối khởi tạo middleware không bảo vệ")
        self.app = app
        self._token = token.encode()
        self._review_token = review_token.encode()

    async def __call__(self, scope, receive, send):
        # lifespan phải đi qua để FastMCP khởi tạo session manager
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http":
            role = self._role(scope)
            if role is not None:
                state = {**scope.get("state", {}), "supervisor_role": role}
                await self.app({**scope, "state": state}, receive, send)
                return
        await self._reject(scope, receive, send)

    def _authorized(self, scope) -> bool:
        return self._role(scope) is not None

    def _role(self, scope) -> str | None:
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                parts = value.split(b" ", 1)
                if len(parts) == 2 and parts[0].lower() == b"bearer":
                    supplied = parts[1].strip()
                    if hmac.compare_digest(supplied, self._token):
                        return "agent"
                    if (self._review_token and scope.get("path") == "/v2/mcp" and
                            hmac.compare_digest(supplied, self._review_token)):
                        return "reviewer"
                return None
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
