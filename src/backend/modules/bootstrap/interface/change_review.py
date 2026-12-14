"""Same-origin Web Admin endpoints. GitHub authorization is single-use per review."""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from uuid import UUID

import httpx
import psycopg
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from modules.bootstrap.interface.management import COOKIE
from modules.bootstrap.interface.management_router import ManagementRequest
from modules.verification.application.change_review import ChangeReview
from modules.verification.domain.preflight import validate_request_id
from modules.verification.infrastructure.change_review import GitHubUserReview, recent_requests


ENDPOINT = "/api/admin/change-review"
CALLBACK = ENDPOINT + "/callback"
TTL = 300
FAILURES = (ValueError, TypeError, KeyError, AttributeError, PermissionError, RecursionError, httpx.HTTPError, psycopg.Error)


@dataclass(repr=False)
class Authorization:
    session: bytes
    key: tuple
    marker: str
    expires: float
    client: str
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(48))
    browser: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    user: dict | None = None
    token: str | None = None


def install_change_review(management, router, origin, *, enabled, secret_file):
    if not enabled:
        return
    submissions = router.review_submissions
    if not secret_file or not Path(secret_file).is_absolute() or not submissions or not submissions.integrations:
        raise ValueError("change review requires a configured GitHub App and absolute secret file")
    secret = Path(secret_file).read_text(encoding="utf-8").strip()
    if not secret or len({item.client_id for item in submissions.integrations.values() if item.client_id}) != 1:
        raise ValueError("change review requires a single GitHub App client")
    github = GitHubUserReview(secret, origin + CALLBACK)
    service = ChangeReview(submissions, github, partial(recent_requests, submissions.preflight.queue.connect))
    register_routes(management, service, origin)


def register_routes(management, service, origin):
    # Only the event loop mutates this cache. Restart, expiry and decision consume the grant.
    pending = {}

    async def callback(request):
        state, code = request.query_params.get("state", ""), request.query_params.get("code", "")
        request.scope["query_string"] = b""
        grant = pending.get(state)
        cookie = "__Host-review-" + state
        failed = PlainTextResponse("Không xác minh được GitHub. Hãy quay lại Supervisor và thử lại.", 403)
        if (not grant or not code or len(code) > 512 or not grant.browser
                or not secrets.compare_digest(request.cookies.get(cookie, "").encode(), grant.browser.encode())):
            return failed
        grant.browser = ""
        try:
            token = await run_in_threadpool(service.github.exchange, grant.client, code, grant.verifier)
            identity = await run_in_threadpool(service.github.identity, token)
            integration = await run_in_threadpool(service.integration, *grant.key[:2])
            if identity["id"] not in integration.reviewer_ids or pending.get(state) is not grant:
                raise PermissionError()
            grant.user, grant.token = identity, token
        except FAILURES:
            pending.pop(state, None)
            return failed
        response = PlainTextResponse("Đã xác minh GitHub. Đóng thẻ này và quay lại Supervisor để quyết định.")
        response.delete_cookie(cookie, secure=True, httponly=True, samesite="lax")
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    async def command(request):
        session = request.cookies.get(COOKIE, "")
        if (not session or request.headers.get("origin") != origin
                or request.headers.get("content-type", "").split(";")[0] != "application/json"):
            return JSONResponse({"error": "Forbidden"}, 403)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 16384:
                return JSONResponse({"error": "Request too large"}, 413)

        def authorize():
            result = management.state.management_handler(ManagementRequest("session", "GET", {}, session, ""), None)
            return result.status_code == 200 and json.loads(result.body)["role"] == "admin"

        try:
            if not await run_in_threadpool(authorize):
                return JSONResponse({"error": "Forbidden"}, 403)
            data = json.loads(body)
            project, workflow = UUID(data["project_id"]), UUID(data["workflow_id"])
            action = data["action"]
            if action == "list":
                return JSONResponse(await run_in_threadpool(service.list_requests, project, workflow))
            key = (project, workflow, data["request_id"])
            validate_request_id(key[2])
            loop = asyncio.get_running_loop()
            digest = hashlib.sha256(session.encode()).digest()
            if action == "inspect":
                return JSONResponse(await run_in_threadpool(service.context, key))
            if action == "authorize":
                context = await run_in_threadpool(service.context, key)
                integration = await run_in_threadpool(service.integration, project, workflow)
                if not integration.client_id or context["review_marker"] != data["marker"] or len(pending) >= 128:
                    raise ValueError()
                state = secrets.token_urlsafe(32)
                grant = Authorization(digest, key, data["marker"], loop.time() + TTL, integration.client_id)
                pending[state] = grant
                loop.call_later(TTL, pending.pop, state, None)
                response = JSONResponse({
                    "state": state, "url": service.github.authorize_url(grant.client, state, grant.verifier),
                })
                response.set_cookie("__Host-review-" + state, grant.browser, secure=True, httponly=True,
                                    samesite="lax", max_age=TTL)
                return response
            state = data["state"]
            grant = pending.get(state)
            if (not grant or grant.key != key or grant.session != digest
                    or grant.marker != data["marker"] or loop.time() >= grant.expires):
                raise ValueError()
            if action == "identity":
                return JSONResponse({"user": grant.user})
            if action != "decide" or not grant.user or not grant.token:
                raise ValueError()
            pending.pop(state)
            result = await run_in_threadpool(
                service.decide, key, grant.marker, grant.token, grant.user["id"], data["event"],
                data["comment"], lambda: authorize() and loop.time() < grant.expires,
            )
            return JSONResponse(result)
        except FAILURES:
            return JSONResponse({"error": "Không thể xác nhận. Kiểm tra quyền, STOP và trạng thái PR trước khi thử lại."}, 409)

    management.router.routes.extend([Route(ENDPOINT, command, methods=["POST"]), Route(CALLBACK, callback)])
    management.state.change_review = True
