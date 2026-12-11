"""Same-origin, role-aware management API. No execution endpoints."""
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from pathlib import Path
from uuid import uuid4, UUID
import os
import accounts
import credential_vault as vault
import reviewer_provider
from git_branch import valid_branch
from environment_catalog import Catalog, EnvironmentError, inventory
from setup_state import initialize, snapshot, invalidate
from setup_jobs import enqueue, jobs, cancel, cancel_queued, QueueFull
from urllib.parse import urlsplit
import re
import json
import math

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

COOKIE = 'supervisor_admin'
LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = 900  # seconds


def login_retry_after(ages, limit=LOGIN_FAILURE_LIMIT, window=LOGIN_FAILURE_WINDOW):
    """Seconds a source must wait, given the age in seconds of its recorded failures (0 = allowed)."""
    recent = sorted(max(a, 0) for a in ages if a < window)  # youngest first; clock skew counts as 0
    if len(recent) < limit:
        return 0
    # Allowed again once fewer than `limit` failures remain inside the window.
    return max(1, math.ceil(window - recent[limit - 1]))


def validate_project(data):
    if not isinstance(data, dict):
        raise ValueError('invalid project')
    key, name, remote, branch = (data.get(k) for k in ('key', 'name', 'git_remote', 'git_branch'))
    if not all(isinstance(v, str) for v in (key, name, remote, branch)):
        raise ValueError('invalid project fields')
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,62}', key) or not name.strip() or len(name) > 200:
        raise ValueError('invalid project identity')
    url = urlsplit(remote)
    if (len(remote) > 2048 or url.scheme != 'https' or not url.hostname or url.username
            or url.password or url.query or url.fragment or any(c.isspace() for c in remote)):
        raise ValueError('use an HTTPS Git URL without credentials')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,254}', branch) or '..' in branch or '//' in branch or branch.endswith(('/', '.lock', '.')):
        raise ValueError('invalid branch')
    return key, name.strip(), remote, branch


def validate_release_branches(data):
    if not isinstance(data, dict) or set(data) != {'review_branch', 'main_branch'}:
        raise ValueError('provide a review branch and a main branch')
    review, main = data['review_branch'], data['main_branch']
    if any(not isinstance(branch, str) or branch == 'HEAD' or not valid_branch(branch)
           for branch in (review, main)):
        raise ValueError('enter valid Git branch names')
    if review == main:
        raise ValueError('the review branch and main branch must differ')
    return review, main


def login_role(supplied, admin, viewer):
    if not isinstance(supplied, str):
        return None
    digest = sha256(supplied.encode()).digest()
    if compare_digest(digest, sha256(admin.encode()).digest()):
        return 'admin'
    if viewer and compare_digest(digest, sha256(viewer.encode()).digest()):
        return 'viewer'
    return None


ADMIN_ONLY = ('credentials', 'git-credentials', 'accounts', 'manage', 'activation', 'reviewer-provider')


def role_allows(role, method, path):
    return role == 'admin' or (role == 'viewer' and path not in ADMIN_ONLY and (method == 'GET' or path in ('logout', 'password')))


def build_management(dsn, admin_secret, origin, static_dir=None, viewer_secret=None, secret_login=True, vault_keys=None,
                     portal=None):
    import psycopg
    from psycopg.errors import UniqueViolation
    if len(admin_secret) < 32 or not origin.startswith('https://') or origin.endswith('/'):
        raise ValueError('management requires a strong separate secret and HTTPS origin')
    if viewer_secret and (len(viewer_secret) < 32 or viewer_secret == admin_secret):
        raise ValueError("viewer secret must be strong and distinct")
    catalog_path = os.environ.get("SUPERVISOR_ENVIRONMENT_CATALOG", "")
    catalog = Catalog.load(catalog_path)
    environment_enabled = bool(catalog_path and os.environ.get("SUPERVISOR_TOOL_CACHE", ""))
    def digest(value):
        return sha256(value.encode()).digest()
    def authorized(request):
        """(role, account id, username) for a live session, else None. An account session follows the account:
        disabled accounts and role changes end it immediately."""
        token = request.cookies.get(COOKIE, '')
        if not token or len(token) > 128:
            return None
        with psycopg.connect(dsn) as db:
            row = db.execute('''SELECT s.role, s.account_id, a.role, a.disabled_at, a.username
                FROM management_sessions s LEFT JOIN management_accounts a ON a.id=s.account_id
                WHERE s.digest=%s AND s.expires_at>now()''', (digest(token),)).fetchone()
        if not row:
            return None
        role, account, account_role, disabled, username = row
        if account is None:
            return role, None, None
        return (account_role, account, username) if disabled is None and account_role == role else None
    def secret_login_allowed(db):
        return secret_login or not db.execute("SELECT 1 FROM management_accounts WHERE role='admin' AND disabled_at IS NULL LIMIT 1").fetchone()
    def audit(db, action, role, account, project=None):
        db.execute('INSERT INTO management_audit(action,project_id,actor_role,actor_id) VALUES (%s,%s,%s,%s)', (action, project, role, account))
    def error(message, status):
        return JSONResponse({'error': message}, status_code=status)
    def account_endpoint(db, request, data, path, role, account):
        def fail(exc):
            db.rollback()
            text = str(exc)
            return error(text, 404 if text == 'account not found' else 400)
        try:
            if path == 'accounts' and request.method == 'GET':
                return JSONResponse(accounts.list_accounts(db))
            if not isinstance(data, dict):
                return error('invalid account request', 400)
            if path == 'password':
                if account is None:
                    return error('sign in with an individual account', 403)
                accounts.change_password(db, account, data.get('current'), data.get('new'))
                return JSONResponse({'changed': True})
            if account is None:
                # The shared secret may only bootstrap the first administrator; accounts then manage themselves.
                if path == 'accounts' and not db.execute('SELECT 1 FROM management_accounts LIMIT 1').fetchone():
                    ident = accounts.create_account(db, data.get('username'), data.get('password'), data.get('role'))
                    return JSONResponse({'id': str(ident)}, status_code=201)
                return error('sign in with an individual account', 403)
            if path == 'accounts':
                ident = accounts.create_account(db, data.get('username'), data.get('password'), data.get('role'), actor=account)
                return JSONResponse({'id': str(ident)}, status_code=201)
            target = UUID(request.path_params['account_id'])
            action = data.get('action')
            if action == 'disable' or action == 'enable':
                accounts.set_disabled(db, account, target, action == 'disable')
            elif action == 'role':
                accounts.set_role(db, account, target, data.get('role'))
            elif action == 'reset_password':
                accounts.reset_password(db, account, target, data.get('password'))
            else:
                return error('invalid account request', 400)
            return JSONResponse({'ok': True})
        except accounts.AccountError as exc:
            return fail(exc)
        except (ValueError, KeyError):
            db.rollback()
            return error('invalid account request', 400)
    def git_credential_endpoint(db, request, data, project, role, account):
        """Admin-only Git credential vault. A token is accepted in a POST body and is never returned,
        logged or audited; the host always comes from the project's registered remote."""
        if vault_keys is None:
            return error('credential vault is not configured', 503)
        try:
            if request.method == 'GET':
                return JSONResponse(vault.list_credentials(db, project))
            if not isinstance(data, dict):
                return error('invalid credential request', 400)
            action = data.get('action')
            if action == 'store':
                remote = db.execute('SELECT git_remote FROM projects WHERE id=%s', (project,)).fetchone()[0]
                ident = vault.store(db, vault_keys, project, vault.host_of_remote(remote), data.get('username'), data.get('token'), account, role)
                return JSONResponse({'id': str(ident)}, status_code=201)
            ident = UUID(data.get('id'))
            if action == 'rotate':
                vault.rotate(db, vault_keys, project, ident, data.get('token'), data.get('username'), account, role)
            elif action == 'revoke':
                vault.revoke(db, project, ident, account, role)
            else:
                return error('invalid credential request', 400)
            return JSONResponse({'ok': True})
        except vault.VaultError as exc:
            db.rollback()
            text = str(exc)
            return error(text, 404 if text == 'credential not found' else 400)
        except (ValueError, TypeError, AttributeError):
            db.rollback()
            return error('invalid credential request', 400)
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
        return await run_in_threadpool(handle, request, data)
    def handle(request, data):
        path = request.url.path.rstrip('/').split('/')[-1]
        if path == 'login':
            creds = data if isinstance(data, dict) else {}
            # Throttle per source address. Behind a reverse proxy, run uvicorn with --proxy-headers
            # and --forwarded-allow-ips restricted to that proxy so client.host is the real client.
            source = (request.client.host if request.client else 'unknown')[:64]
            with psycopg.connect(dsn) as db:
                # Serialize attempts from one source so concurrent guesses cannot exceed the limit.
                db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('login:' + source,))
                db.execute("DELETE FROM management_login_failures WHERE failed_at < now() - interval '1 day'")
                ages = [float(a) for a, in db.execute(
                    'SELECT extract(epoch FROM clock_timestamp() - failed_at) FROM management_login_failures WHERE source=%s AND failed_at > clock_timestamp() - make_interval(secs => %s)',
                    (source, LOGIN_FAILURE_WINDOW))]
                wait = login_retry_after(ages)
                if wait:
                    # Rejected before the secret is checked, so a blocked source learns nothing.
                    response = error('too many attempts', 429)
                    response.headers['Retry-After'] = str(wait)
                    return response
                account = None
                if 'username' in creds or 'password' in creds:
                    found = accounts.authenticate(db, creds.get('username'), creds.get('password'))
                    role, account = (found[1], found[0]) if found else (None, None)
                else:
                    role = login_role(creds.get('secret'), admin_secret, viewer_secret) if secret_login_allowed(db) else None
                if role is None:
                    db.execute('INSERT INTO management_login_failures(source,failed_at) VALUES (%s,clock_timestamp())', (source,))
                    if len(ages) + 1 >= LOGIN_FAILURE_LIMIT:
                        db.execute("INSERT INTO management_audit(action) VALUES ('login_locked')")
                    return error('unauthorized', 401)
                db.execute('DELETE FROM management_login_failures WHERE source=%s', (source,))
                token = token_urlsafe(32)
                db.execute('DELETE FROM management_sessions WHERE expires_at<=now()')
                db.execute("INSERT INTO management_sessions(digest,expires_at,role,account_id) VALUES (%s, now()+interval '8 hours',%s,%s)", (digest(token),role,account))
                audit(db, 'login', role, account)
            response = JSONResponse({'ok': True, 'role': role})
            response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite='strict', max_age=28800, path='/api/admin')
            return response
        session = authorized(request)
        if not session:
            return error('unauthorized', 401)
        role, account, username = session
        if not role_allows(role, request.method, path):
            return error("forbidden", 403)
        with psycopg.connect(dsn) as db:
            if path == 'logout':
                db.execute('DELETE FROM management_sessions WHERE digest=%s', (digest(request.cookies[COOKIE]),))
                audit(db, 'logout', role, account)
                response = JSONResponse({'ok': True})
                response.delete_cookie(COOKIE, path='/api/admin', secure=True, httponly=True, samesite='strict')
                return response
            if path == 'session':
                return JSONResponse({'role': role, **({'username': username} if username else {})})
            if path in ('accounts', 'manage', 'password'):
                return account_endpoint(db, request, data, path, role, account)
            if path == 'reviewer-provider':
                if request.method == 'GET':
                    return JSONResponse({
                        **reviewer_provider.settings(reviewer_provider.load_row(db)),
                        'enabled': vault_keys is not None,
                    })
                if vault_keys is None:
                    return error('Kho lưu trữ API key chưa được cấu hình.', 503)
                try:
                    saved = reviewer_provider.test_and_save(db, vault_keys, data)
                except vault.VaultError:
                    return error('Không thể truy cập khóa trong kho lưu trữ.', 503)
                except reviewer_provider.ProviderError as failure:
                    return error(str(failure), 400)
                audit(db, 'reviewer_provider_saved', role, account)
                return JSONResponse({**saved, 'enabled': True})
            if path == 'environment-catalog':
                return JSONResponse({**catalog.describe(), 'inventory': inventory(catalog), 'enabled': environment_enabled})
            if path in ('workflows', 'setup', 'stop', 'credentials', 'git-credentials', 'jobs', 'cancel', 'invalidate',
                        'environment-profile', 'activation', 'release-branches'):
                try:
                    project = UUID(request.path_params['project_id'])
                except (ValueError, KeyError):
                    return error('invalid project', 400)
                if not db.execute('SELECT 1 FROM projects WHERE id=%s', (project,)).fetchone():
                    return error('project not found', 404)
                if path == 'release-branches':
                    if request.method == 'GET':
                        row = db.execute(
                            "SELECT review_branch,main_branch FROM project_release_branches WHERE project_id=%s",
                            (project,),
                        ).fetchone()
                        return JSONResponse(dict(zip(('review_branch', 'main_branch'), row)) if row else None)
                    try:
                        review, main = validate_release_branches(data)
                    except ValueError as failure:
                        return error(str(failure), 400)
                    saved = db.execute("""
                        INSERT INTO project_release_branches(project_id,review_branch,main_branch)
                        VALUES (%s,%s,%s)
                        ON CONFLICT (project_id) DO UPDATE
                        SET review_branch=excluded.review_branch, main_branch=excluded.main_branch
                        WHERE (project_release_branches.review_branch, project_release_branches.main_branch)
                              IS DISTINCT FROM (excluded.review_branch, excluded.main_branch)
                        RETURNING project_id
                    """, (project, review, main)).fetchone()
                    if saved:
                        audit(db, 'release_branches', role, account, project)
                    return JSONResponse({'review_branch': review, 'main_branch': main})
                if path == 'git-credentials':
                    return git_credential_endpoint(db, request, data, project, role, account)
                if path == 'activation':
                    if portal is None:
                        return error("portal activation is unavailable", 503)
                    automatic = portal.automatic

                    def activation_status():
                        status = portal.status(db, project, origin)
                        if automatic:
                            managed = automatic.status(db, project, portal.row(db, project))
                            if managed is not None:
                                status["automatic"] = managed
                                status.pop("agent_config", None)
                                status.pop("reviewer_binding", None)
                        return JSONResponse(status)

                    if request.method == 'GET':
                        return activation_status()
                    if not isinstance(data, dict):
                        return error("invalid activation request", 400)
                    action = data.get("action")
                    is_managed = automatic and automatic.status(db, project, portal.row(db, project)) is not None
                    try:
                        if action == "verify_and_activate" and is_managed:
                            if automatic.start(db, project):
                                audit(db, "portal_verify_and_activate", role, account, project)
                            return activation_status()
                        if action == "review_budget" and is_managed and "budget" in data:
                            automatic.save_budget(db, project, data["budget"])
                        elif is_managed:
                            return error("use automatic project activation", 409)
                        elif action == "agent":
                            portal.save_agent(db, project, data)
                        elif action == "reviewer":
                            portal.save_reviewer(db, project, data)
                        elif action == "activate":
                            portal.activate(db, project)
                        else:
                            return error("invalid activation request", 400)
                    except QueueFull:
                        db.rollback()
                        return error("setup queue is full", 429)
                    except ValueError as failure:
                        db.rollback()
                        return error(str(failure), 409)
                    audit(db, f"portal_{action}", role, account, project)
                    return activation_status()
                if path == 'environment-profile':
                    if request.method == 'GET':
                        row = db.execute("SELECT profile FROM project_environment_profiles WHERE project_id=%s",
                                         (project,)).fetchone()
                        return JSONResponse(row[0] if row else None)
                    if not environment_enabled:
                        return error("environment catalog is unavailable", 503)
                    try:
                        profile = catalog.validate(data)
                    except EnvironmentError:
                        return error("select only approved tool releases and services", 400)
                    # Match job lock ordering and make profile save, revision fencing and audit atomic.
                    states = db.execute("""
                        SELECT step,state FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE
                    """, (project,)).fetchall()
                    if len(states) != 8 or any(state != 'passed' for _, state in states[:3]):
                        return error("complete discovery before saving an environment profile", 409)
                    current = db.execute("SELECT profile FROM project_environment_profiles WHERE project_id=%s",
                                         (project,)).fetchone()
                    if current and current[0] == profile:
                        return JSONResponse(profile)
                    from psycopg.types.json import Jsonb

                    try:
                        invalidate(db, project, 4)
                    except ValueError:
                        return error("environment profile is frozen", 409)
                    cancel_queued(db, project, 4)
                    db.execute("""
                        INSERT INTO project_environment_profiles(project_id,profile) VALUES (%s,%s)
                        ON CONFLICT(project_id) DO UPDATE SET profile=excluded.profile
                    """, (project, Jsonb(profile)))
                    audit(db, 'environment_profile', role, account, project)
                    return JSONResponse(profile)
                if path == 'credentials':
                    if request.method == 'GET':
                        rows = db.execute('SELECT credential_id,role,issued_at,revoked_at FROM project_tokens WHERE project_id=%s AND credential_id IS NOT NULL ORDER BY issued_at DESC', (project,))
                        return JSONResponse([{'id':str(i),'role':r,'issued_at':str(t),'revoked':v is not None} for i,r,t,v in rows])
                    try:
                        action = data['action']
                        if action == 'issue':
                            automatic = portal.automatic if portal else None
                            if automatic and automatic.status(db, project, portal.row(db, project)) is not None:
                                return error("credentials are managed by automatic activation", 409)
                            kind = data['role']
                            if kind not in ('agent','reviewer'):
                                raise ValueError()
                            token, ident = token_urlsafe(32), uuid4()
                            db.execute('INSERT INTO project_tokens(digest,project_id,role,credential_id) VALUES (%s,%s,%s,%s)', (digest(token),project,kind,ident))
                            result = {'id':str(ident),'token':token}
                        elif action == 'revoke':
                            ident = UUID(data['id'])
                            row = db.execute('UPDATE project_tokens SET revoked_at=now() WHERE project_id=%s AND credential_id=%s AND revoked_at IS NULL RETURNING credential_id',(project,ident)).fetchone()
                            if not row:
                                return error('credential not found',404)
                            result = {'revoked':True}
                        else:
                            raise ValueError()
                    except (ValueError,KeyError,TypeError,AttributeError):
                        return error('invalid credential request',400)
                    audit(db, 'credential_'+action, role, account, project)
                    return JSONResponse(result,headers={'Cache-Control':'no-store'})
                if path == 'cancel':
                    try:
                        job = UUID(request.path_params['job_id'])
                    except (ValueError, KeyError):
                        return error('invalid job', 400)
                    try:
                        outcome = cancel(db, project, job)
                    except LookupError:
                        return error('job not found', 404)
                    except ValueError:
                        return error('job cannot be cancelled', 409)
                    if outcome == 'cancelling':
                        # Running job: the request is stored; the worker stops it and records the final state.
                        audit(db, 'setup_cancel_request', role, account, project)
                        return JSONResponse({'cancelling': True}, status_code=202)
                    audit(db, 'setup_cancel', role, account, project)
                    return JSONResponse({'cancelled': True})
                if path == 'invalidate':
                    try:
                        step = data['step']
                        invalidate(db, project, step)
                    except (ValueError, KeyError, TypeError):
                        return error('invalidation unavailable', 409)
                    dropped = cancel_queued(db, project, step)
                    audit(db, 'setup_invalidate', role, account, project)
                    return JSONResponse({'invalidated': step, 'queued_jobs_cancelled': dropped})
                if path == 'jobs':
                    if request.method == 'GET':
                        return JSONResponse(jobs(db, project))
                    try:
                        ident = enqueue(db, project, data['step'])
                    except QueueFull:
                        return error('setup queue is full; retry later', 429)
                    except (ValueError, KeyError, TypeError):
                        return error('step unavailable', 409)
                    audit(db, 'setup_enqueue', role, account, project)
                    return JSONResponse({'id':ident},status_code=202)
                if path == 'setup':
                    return JSONResponse(snapshot(db, project))
                if path == 'workflows':
                    rows = db.execute('SELECT id,stop_active FROM project_workflows WHERE project_id=%s ORDER BY id',(project,))
                    return JSONResponse([{'id':str(i),'stop_active':active} for i,active in rows])
                try:
                    workflow = UUID(request.path_params['workflow_id'])
                    active = data['active']
                    if type(active) is not bool:
                        raise ValueError()
                except (ValueError, KeyError, TypeError):
                    return error('invalid stop request', 400)
                row = db.execute("""UPDATE project_workflows SET stop_active=%s,
                    stop_generation=stop_generation+CASE WHEN %s AND NOT stop_active THEN 1 ELSE 0 END
                    WHERE project_id=%s AND id=%s RETURNING id""",(active,active,project,workflow)).fetchone()
                if not row:
                    return error('workflow not found',404)
                audit(db, 'stop' if active else 'resume', role, account, project)
                return JSONResponse({'stop_active':active})
            if path == 'audit':
                rows = db.execute('''
                    SELECT e.occurred_at, e.action, e.project_id, e.actor_role, a.username
                    FROM management_audit e LEFT JOIN management_accounts a ON a.id=e.actor_id
                    ORDER BY e.id DESC LIMIT 100
                ''').fetchall()
                return JSONResponse([
                    {'at': str(at), 'action': action, 'project_id': str(project) if project else None,
                     'actor_role': actor_role, 'actor': actor if role == 'admin' else None}
                    for at, action, project, actor_role, actor in rows
                ])
            if request.method == 'GET':
                rows = db.execute('SELECT id, project_key, name, git_remote, git_branch FROM projects ORDER BY project_key').fetchall()
                return JSONResponse([dict(zip(('id','key','name','git_remote','git_branch'), (str(r[0]), *r[1:]))) for r in rows])
            try:
                key, name, remote, branch = validate_project(data)
                project, workflow = uuid4(), uuid4()
                db.execute('INSERT INTO projects(id,project_key,name,git_remote,git_branch) VALUES (%s,%s,%s,%s,%s)', (project,key,name,remote,branch))
                db.execute('INSERT INTO project_workflows(project_id,id) VALUES (%s,%s)', (project,workflow))
                initialize(db, project)
                audit(db, 'register', role, account, project)
                return JSONResponse({'id':str(project),'workflow_id':str(workflow),'status':'registered'}, status_code=201)
            except ValueError:
                return error('invalid project fields', 400)
            except UniqueViolation:
                db.rollback()
                return error('project already exists', 409)
    routes = [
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
        if request.url.path.startswith('/api/admin/'):
            response.headers['Cache-Control'] = 'no-store'
        return response
    # Declared through the constructor: the Starlette.middleware decorator was removed in Starlette 1.x.
    app = Starlette(routes=routes, middleware=[Middleware(BaseHTTPMiddleware, dispatch=no_cache)])
    return app
