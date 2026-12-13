"""Same-origin, role-aware management API. No execution endpoints."""
import json
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

from modules.bootstrap.interface.management_router import ManagementRequest
from modules.bootstrap.infrastructure.management_runtime import build_management_handler

COOKIE = 'supervisor_admin'
CONNECTOR_EXCHANGE = '/api/connector/exchange'
CONNECTOR_PATHS = (CONNECTOR_EXCHANGE, '/api/connector/device/start', '/api/connector/device/poll')


def set_session(response, token):
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite='strict', max_age=28800, path='/api/admin')


def clear_session(response):
    response.delete_cookie(COOKIE, path='/api/admin', secure=True, httponly=True, samesite='strict')


def respond(data, *, status_code=200, sensitive=False, session_token=None, end_session=False):
    headers = {'Cache-Control': 'no-store'} if sensitive else None
    response = JSONResponse(data, status_code=status_code, headers=headers)
    if session_token is not None:
        set_session(response, session_token)
    elif end_session:
        clear_session(response)
    return response


def error(message, status, *, retry_after=None):
    response = JSONResponse({'error': message}, status_code=status)
    if retry_after is not None:
        response.headers['Retry-After'] = str(retry_after)
    return response


def build_management(dsn, admin_secret, origin, static_dir=None, viewer_secret=None, secret_login=True, vault_keys=None,
                     portal=None):
    handle = build_management_handler(
        dsn=dsn, admin_secret=admin_secret, origin=origin, viewer_secret=viewer_secret,
        secret_login=secret_login, vault_keys=vault_keys, portal=portal, respond=respond, error=error,
    )

    async def api(request):
        # DB calls are synchronous; run all request handling in a worker thread.
        from starlette.concurrency import run_in_threadpool
        data = None
        if request.method == 'POST':
            if request.scope['path'] in CONNECTOR_PATHS:
                if request.scope['scheme'] != 'https' or request.headers.get('origin', origin) != origin:
                    return error('secure exchange required', 403)
            elif request.headers.get('origin') != origin:
                return error('invalid origin or content type', 403)
            if request.headers.get('content-type','').split(';')[0] != 'application/json':
                return error('invalid origin or content type', 403)
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 8192:
                    return error('request too large', 413)
            try:
                data = json.loads(body)
            except (ValueError, UnicodeError, RecursionError):
                return error('invalid JSON', 400)
        command = ManagementRequest(
            action=request.scope['path'].rstrip('/').split('/')[-1],
            method=request.method,
            path_params=request.path_params,
            session_token=request.cookies.get(COOKIE, ''),
            source=(request.client.host if request.client else 'unknown')[:64],
        )
        result = await run_in_threadpool(handle, command, data)
        if (command.action == "session" and result.status_code == 200
                and getattr(request.app.state, "change_review", False)):
            identity = json.loads(result.body)
            if identity.get("role") == "admin":
                return respond({**identity, "change_review": True})
        return result

    routes = [
        *(Route(path, api, methods=['POST']) for path in CONNECTOR_PATHS),
        Route('/api/admin/projects/{project_id}/connectors', api, methods=['GET', 'POST']),
        Route('/api/admin/login', api, methods=['POST']),
        Route('/api/admin/logout', api, methods=['POST']),
        Route('/api/admin/session', api, methods=['GET']),
        Route('/api/admin/accounts', api, methods=['GET', 'POST']),
        Route('/api/admin/accounts/{account_id}/manage', api, methods=['POST']),
        Route('/api/admin/password', api, methods=['POST']),
        Route('/api/admin/reviewer-provider', api, methods=['GET', 'POST']),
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
        if request.scope['path'].startswith('/api/admin/') or request.scope['path'] in CONNECTOR_PATHS:
            response.headers['Cache-Control'] = 'no-store'
        return response
    # Declared through the constructor: the Starlette.middleware decorator was removed in Starlette 1.x.
    app = Starlette(routes=routes, middleware=[Middleware(BaseHTTPMiddleware, dispatch=no_cache)])
    app.state.management_handler = handle
    return app
