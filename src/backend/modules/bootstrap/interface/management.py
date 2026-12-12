"""Same-origin, role-aware management API. No execution endpoints."""
import json
import os
from functools import partial
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

from modules.bootstrap.application.management import ManagementRequest, build_handler
from modules.bootstrap.domain.management import (
    validate_project as validate_project,
    validate_release_branches as validate_release_branches,
)
from modules.onboarding.infrastructure.environment_catalog import Catalog
from modules.onboarding.infrastructure.setup_jobs import enqueue

COOKIE = 'supervisor_admin'


def set_session(response, token):
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite='strict', max_age=28800, path='/api/admin')


def clear_session(response):
    response.delete_cookie(COOKIE, path='/api/admin', secure=True, httponly=True, samesite='strict')


def error(message, status):
    return JSONResponse({'error': message}, status_code=status)


def build_management(dsn, admin_secret, origin, static_dir=None, viewer_secret=None, secret_login=True, vault_keys=None,
                     portal=None):
    import psycopg
    from psycopg.errors import UniqueViolation
    from psycopg.types.json import Jsonb
    if len(admin_secret) < 32 or not origin.startswith('https://') or origin.endswith('/'):
        raise ValueError('management requires a strong separate secret and HTTPS origin')
    if viewer_secret and (len(viewer_secret) < 32 or viewer_secret == admin_secret):
        raise ValueError("viewer secret must be strong and distinct")
    catalog_path = os.environ.get("SUPERVISOR_ENVIRONMENT_CATALOG", "")
    catalog = Catalog.load(catalog_path)
    environment_enabled = bool(catalog_path and os.environ.get("SUPERVISOR_TOOL_CACHE", ""))

    handle = build_handler(
        connect=lambda: psycopg.connect(dsn), unique_violation=UniqueViolation, jsonb=Jsonb,
        admin_secret=admin_secret, viewer_secret=viewer_secret, secret_login=secret_login,
        origin=origin, portal=portal, vault_keys=vault_keys, catalog=catalog,
        environment_enabled=environment_enabled, enqueue_job=partial(enqueue, env=os.environ),
        respond=JSONResponse, set_session=set_session, clear_session=clear_session,
    )

    async def api(request):
        # DB calls are synchronous; run all request handling in a worker thread.
        from starlette.concurrency import run_in_threadpool
        data = None
        if request.method == 'POST':
            if request.headers.get('origin') != origin or request.headers.get('content-type','').split(';')[0] != 'application/json':
                return error('invalid origin or content type', 403)
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 8192:
                    return error('request too large', 413)
            try:
                data = json.loads(body)
            except (ValueError, UnicodeError):
                return error('invalid JSON', 400)
        command = ManagementRequest(
            action=request.url.path.rstrip('/').split('/')[-1],
            method=request.method,
            path_params=request.path_params,
            session_token=request.cookies.get(COOKIE, ''),
            source=(request.client.host if request.client else 'unknown')[:64],
        )
        return await run_in_threadpool(handle, command, data)

    routes = [
        Route('/api/admin/login', api, methods=['POST']),
        Route('/api/admin/logout', api, methods=['POST']),
        Route('/api/admin/session', api, methods=['GET']),
        Route('/api/admin/accounts', api, methods=['GET', 'POST']),
        Route('/api/admin/accounts/{account_id}/manage', api, methods=['POST']),
        Route('/api/admin/password', api, methods=['POST']),
        Route('/api/admin/projects', api, methods=['GET', 'POST']),
        Route('/api/admin/projects/{project_id}/credentials', api, methods=['GET', 'POST']),
        Route('/api/admin/projects/{project_id}/git-credentials', api, methods=['GET', 'POST']),
        Route('/api/admin/projects/{project_id}/workflows', api, methods=['GET']),
        Route('/api/admin/projects/{project_id}/workflows/{workflow_id}/stop', api, methods=['POST']),
        Route('/api/admin/audit', api, methods=['GET']),
        Route('/api/admin/projects/{project_id}/setup', api, methods=['GET']),
        Route('/api/admin/projects/{project_id}/jobs', api, methods=['GET', 'POST']),
        Route('/api/admin/projects/{project_id}/jobs/{job_id}/cancel', api, methods=['POST']),
        Route('/api/admin/projects/{project_id}/invalidate', api, methods=['POST']),
        Route('/api/admin/environment-catalog', api, methods=['GET']),
        Route('/api/admin/projects/{project_id}/environment-profile', api, methods=['GET', 'POST']),
        Route('/api/admin/projects/{project_id}/release-branches', api, methods=['GET', 'POST']),
        Route('/api/admin/projects/{project_id}/activation', api, methods=['GET', 'POST']),
    ]
    if static_dir and Path(static_dir).is_dir():
        routes.append(Mount('/admin', app=StaticFiles(directory=static_dir, html=True)))
    async def no_cache(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith('/api/admin/'):
            response.headers['Cache-Control'] = 'no-store'
        return response
    # Declared through the constructor: the Starlette.middleware decorator was removed in Starlette 1.x.
    app = Starlette(routes=routes, middleware=[Middleware(BaseHTTPMiddleware, dispatch=no_cache)])
    return app
