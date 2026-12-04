"""Middleware ASGI: yêu cầu header `Authorization: Bearer <token>`."""
from __future__ import annotations

import hmac
import json


class BearerAuthMiddleware:
    def __init__(self, app, token: str):
        if not token:
            raise ValueError("token rỗng: từ chối khởi tạo middleware không bảo vệ")
        self.app = app
        self._token = token.encode()

    async def __call__(self, scope, receive, send):
        # lifespan phải đi qua để FastMCP khởi tạo session manager
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and self._authorized(scope):
            await self.app(scope, receive, send)
            return
        await self._reject(scope, receive, send)

    def _authorized(self, scope) -> bool:
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                parts = value.split(b" ", 1)
                if len(parts) == 2 and parts[0].lower() == b"bearer":
                    return hmac.compare_digest(parts[1].strip(), self._token)
        return False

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
