"""Dedicated Actions ingress. Never fall back to admin or MCP authentication."""
import json
from pathlib import Path
import re
from uuid import UUID

import httpx
import psycopg
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from modules.verification.application.actions import Actions
from modules.verification.application.merge import MergeWorker
from modules.verification.infrastructure.actions_oidc import ActionsOIDC
from modules.verification.infrastructure.actions_repository import ActionsReader
from modules.verification.infrastructure.merge_queue import MergeQueue


def actions_gateway(fallback, router, filename, origin):
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+", origin) or not Path(filename).is_absolute():
        raise ValueError("expected HTTPS origin and absolute Actions config")
    verifier = ActionsOIDC(origin + "/api/actions")
    submissions = router.review_submissions
    apps, bindings = {}, {}
    for name, item in json.loads(Path(filename).read_text(encoding="utf8")).items():
        workflow = UUID(name)
        review = submissions.integrations[workflow]
        branch = item["main_branch"]
        if (review.repository_id in bindings or workflow in apps
                or not isinstance(branch, str) or not branch or item["repository_id"] != review.repository_id):
            raise ValueError("expected one trusted workflow per repository")
        apps[workflow] = (ActionsReader(review, item), branch, branch, None)
        bindings[review.repository_id] = (workflow, branch)
    if not apps:
        raise ValueError("no Actions workflows")
    worker = MergeWorker(submissions, MergeQueue(submissions.preflight.queue.connect), apps)
    return ingress(fallback, verifier, Actions(worker, bindings))


def ingress(fallback, verifier, service):
    async def dispatch(scope, receive, send):
        path = scope.get("path")
        if scope["type"] != "http" or path not in ("/api/actions/authorize", "/api/actions/report"):
            return await fallback(scope, receive, send)
        request = Request(scope, receive)
        response = Response(status_code=403)
        try:
            headers = request.headers.getlist("authorization")
            if request.method != "POST" or len(headers) != 1 or not headers[0].startswith("Bearer "):
                raise ValueError()
            token = headers[0][7:]
            if not token or len(token) > 16384:
                raise ValueError()
            # A report is only a wake-up. Its body is never evidence.
            claims = await run_in_threadpool(verifier.verify, token)
            grant = await run_in_threadpool(service.process, claims, report=path.endswith("/report"))
            response = JSONResponse(grant) if grant else Response(status_code=204)
        except (ValueError, TypeError, LookupError, AttributeError, PermissionError, RecursionError):
            pass
        except (httpx.HTTPError, psycopg.Error):
            response = Response(status_code=503)
        response.headers["Cache-Control"] = "no-store"
        await response(scope, receive, send)

    return dispatch
