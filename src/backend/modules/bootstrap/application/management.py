"""Synchronous management operations. Keep response creation inside each transaction."""
from dataclasses import dataclass
from secrets import token_urlsafe
from uuid import UUID, uuid4

from modules.access.domain.identity import credential_digest
from modules.access.infrastructure import accounts, credential_vault as vault
from modules.access.infrastructure import management_queries as access_sql
from modules.bootstrap.domain.management import (
    LOGIN_FAILURE_LIMIT, LOGIN_FAILURE_WINDOW, login_retry_after, login_role,
    role_allows, validate_project, validate_release_branches,
)
from modules.onboarding.infrastructure import management_queries as onboarding_sql
from modules.onboarding.infrastructure.environment_catalog import EnvironmentError, inventory
from modules.onboarding.infrastructure.setup_jobs import QueueFull, cancel, jobs
from modules.onboarding.infrastructure.setup_state import initialize, snapshot, invalidate, cancel_queued
from modules.project.infrastructure import management_queries as project_sql


@dataclass(frozen=True)
class ManagementRequest:
    action: str
    method: str
    path_params: dict
    session_token: str
    source: str


def build_handler(*, connect, unique_violation, jsonb, admin_secret, viewer_secret, secret_login,
                  origin, portal, vault_keys, catalog, environment_enabled, enqueue_job,
                  respond, set_session, clear_session):
    def authorized(request):
        """(role, account id, username) for a live session, else None. An account session follows the account:
        disabled accounts and role changes end it immediately."""
        token = request.session_token
        if not token or len(token) > 128:
            return None
        with connect() as db:
            row = access_sql.live_session(db, credential_digest(token)).fetchone()
        if not row:
            return None
        role, account, account_role, disabled, username = row
        if account is None:
            return role, None, None
        return (account_role, account, username) if disabled is None and account_role == role else None

    def secret_login_allowed(db):
        return secret_login or not access_sql.active_admin(db).fetchone()

    def audit(db, action, role, account, project=None):
        access_sql.audit(db, action, project, role, account)

    def error(message, status):
        return respond({'error': message}, status_code=status)

    def account_endpoint(db, request, data, path, role, account):
        def fail(exc):
            db.rollback()
            text = str(exc)
            return error(text, 404 if text == 'account not found' else 400)
        try:
            if path == 'accounts' and request.method == 'GET':
                return respond(accounts.list_accounts(db))
            if not isinstance(data, dict):
                return error('invalid account request', 400)
            if path == 'password':
                if account is None:
                    return error('sign in with an individual account', 403)
                accounts.change_password(db, account, data.get('current'), data.get('new'))
                return respond({'changed': True})
            if account is None:
                # The shared secret may only bootstrap the first administrator; accounts then manage themselves.
                if path == 'accounts' and not access_sql.any_account(db).fetchone():
                    ident = accounts.create_account(db, data.get('username'), data.get('password'), data.get('role'))
                    return respond({'id': str(ident)}, status_code=201)
                return error('sign in with an individual account', 403)
            if path == 'accounts':
                ident = accounts.create_account(db, data.get('username'), data.get('password'), data.get('role'), actor=account)
                return respond({'id': str(ident)}, status_code=201)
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
            return respond({'ok': True})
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
                return respond(vault.list_credentials(db, project))
            if not isinstance(data, dict):
                return error('invalid credential request', 400)
            action = data.get('action')
            if action == 'store':
                remote = project_sql.git_remote(db, project).fetchone()[0]
                ident = vault.store(db, vault_keys, project, vault.host_of_remote(remote), data.get('username'), data.get('token'), account, role)
                return respond({'id': str(ident)}, status_code=201)
            ident = UUID(data.get('id'))
            if action == 'rotate':
                vault.rotate(db, vault_keys, project, ident, data.get('token'), data.get('username'), account, role)
            elif action == 'revoke':
                vault.revoke(db, project, ident, account, role)
            else:
                return error('invalid credential request', 400)
            return respond({'ok': True})
        except vault.VaultError as exc:
            db.rollback()
            text = str(exc)
            return error(text, 404 if text == 'credential not found' else 400)
        except (ValueError, TypeError, AttributeError):
            db.rollback()
            return error('invalid credential request', 400)

    def handle(request, data):
        path = request.action
        if path == 'login':
            creds = data if isinstance(data, dict) else {}
            # Throttle per source address. Behind a reverse proxy, run uvicorn with --proxy-headers
            # and --forwarded-allow-ips restricted to that proxy so client.host is the real client.
            source = request.source
            with connect() as db:
                # Serialize attempts from one source so concurrent guesses cannot exceed the limit.
                access_sql.lock_login(db, 'login:' + source)
                access_sql.expire_failures(db)
                ages = [float(a) for a, in access_sql.failure_ages(db, source, LOGIN_FAILURE_WINDOW)]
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
                    access_sql.record_failure(db, source)
                    if len(ages) + 1 >= LOGIN_FAILURE_LIMIT:
                        access_sql.audit_lockout(db)
                    return error('unauthorized', 401)
                access_sql.clear_failures(db, source)
                token = token_urlsafe(32)
                access_sql.expire_sessions(db)
                access_sql.create_session(db, credential_digest(token), role, account)
                audit(db, 'login', role, account)
            response = respond({'ok': True, 'role': role})
            set_session(response, token)
            return response
        session = authorized(request)
        if not session:
            return error('unauthorized', 401)
        role, account, username = session
        if not role_allows(role, request.method, path):
            return error("forbidden", 403)
        with connect() as db:
            if path == 'logout':
                access_sql.delete_session(db, credential_digest(request.session_token))
                audit(db, 'logout', role, account)
                response = respond({'ok': True})
                clear_session(response)
                return response
            if path == 'session':
                return respond({'role': role, **({'username': username} if username else {})})
            if path in ('accounts', 'manage', 'password'):
                return account_endpoint(db, request, data, path, role, account)
            if path == 'environment-catalog':
                return respond({**catalog.describe(), 'inventory': inventory(catalog), 'enabled': environment_enabled})
            if path in ('workflows', 'setup', 'stop', 'credentials', 'git-credentials', 'jobs', 'cancel', 'invalidate',
                        'environment-profile', 'activation', 'release-branches'):
                try:
                    project = UUID(request.path_params['project_id'])
                except (ValueError, KeyError):
                    return error('invalid project', 400)
                if not project_sql.exists(db, project).fetchone():
                    return error('project not found', 404)
                if path == 'release-branches':
                    if request.method == 'GET':
                        row = project_sql.release_branches(db, project).fetchone()
                        return respond(dict(zip(('review_branch', 'main_branch'), row)) if row else None)
                    try:
                        review, main = validate_release_branches(data)
                    except ValueError as failure:
                        return error(str(failure), 400)
                    saved = project_sql.save_release_branches(db, project, review, main).fetchone()
                    if saved:
                        audit(db, 'release_branches', role, account, project)
                    return respond({'review_branch': review, 'main_branch': main})
                if path == 'git-credentials':
                    return git_credential_endpoint(db, request, data, project, role, account)
                if path == 'activation':
                    if portal is None:
                        return error("portal activation is unavailable", 503)
                    if request.method == 'GET':
                        return respond(portal.status(db, project, origin))
                    if not isinstance(data, dict):
                        return error("invalid activation request", 400)
                    action = data.get("action")
                    try:
                        if action == "agent":
                            portal.save_agent(db, project, data)
                        elif action == "reviewer":
                            portal.save_reviewer(db, project, data)
                        elif action == "activate":
                            portal.activate(db, project)
                        else:
                            return error("invalid activation request", 400)
                    except ValueError as failure:
                        db.rollback()
                        return error(str(failure), 409)
                    audit(db, f"portal_{action}", role, account, project)
                    return respond(portal.status(db, project, origin))
                if path == 'environment-profile':
                    if request.method == 'GET':
                        row = onboarding_sql.profile(db, project).fetchone()
                        return respond(row[0] if row else None)
                    if not environment_enabled:
                        return error("environment catalog is unavailable", 503)
                    try:
                        profile = catalog.validate(data)
                    except EnvironmentError:
                        return error("select only approved tool releases and services", 400)
                    # Match job lock ordering and make profile save, revision fencing and audit atomic.
                    states = onboarding_sql.lock_setup_steps(db, project).fetchall()
                    if len(states) != 8 or any(state != 'passed' for _, state in states[:3]):
                        return error("complete discovery before saving an environment profile", 409)
                    current = onboarding_sql.profile(db, project).fetchone()
                    if current and current[0] == profile:
                        return respond(profile)

                    try:
                        invalidate(db, project, 4)
                    except ValueError:
                        return error("environment profile is frozen", 409)
                    cancel_queued(db, project, 4)
                    onboarding_sql.save_profile(db, project, jsonb(profile))
                    audit(db, 'environment_profile', role, account, project)
                    return respond(profile)
                if path == 'credentials':
                    if request.method == 'GET':
                        rows = access_sql.credentials(db, project)
                        return respond([{'id':str(i),'role':r,'issued_at':str(t),'revoked':v is not None} for i,r,t,v in rows])
                    try:
                        action = data['action']
                        if action == 'issue':
                            kind = data['role']
                            if kind not in ('agent','reviewer'):
                                raise ValueError()
                            token, ident = token_urlsafe(32), uuid4()
                            access_sql.issue_token(db, credential_digest(token), project, kind, ident)
                            result = {'id':str(ident),'token':token}
                        elif action == 'revoke':
                            ident = UUID(data['id'])
                            row = access_sql.revoke_token(db, project, ident).fetchone()
                            if not row:
                                return error('credential not found',404)
                            result = {'revoked':True}
                        else:
                            raise ValueError()
                    except (ValueError,KeyError,TypeError,AttributeError):
                        return error('invalid credential request',400)
                    audit(db, 'credential_'+action, role, account, project)
                    return respond(result,headers={'Cache-Control':'no-store'})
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
                        return respond({'cancelling': True}, status_code=202)
                    audit(db, 'setup_cancel', role, account, project)
                    return respond({'cancelled': True})
                if path == 'invalidate':
                    try:
                        step = data['step']
                        invalidate(db, project, step)
                    except (ValueError, KeyError, TypeError):
                        return error('invalidation unavailable', 409)
                    dropped = cancel_queued(db, project, step)
                    audit(db, 'setup_invalidate', role, account, project)
                    return respond({'invalidated': step, 'queued_jobs_cancelled': dropped})
                if path == 'jobs':
                    if request.method == 'GET':
                        return respond(jobs(db, project))
                    try:
                        ident = enqueue_job(db, project, data['step'])
                    except QueueFull:
                        return error('setup queue is full; retry later', 429)
                    except (ValueError, KeyError, TypeError):
                        return error('step unavailable', 409)
                    audit(db, 'setup_enqueue', role, account, project)
                    return respond({'id':ident},status_code=202)
                if path == 'setup':
                    return respond(snapshot(db, project))
                if path == 'workflows':
                    rows = project_sql.workflows(db, project)
                    return respond([{'id':str(i),'stop_active':active} for i,active in rows])
                try:
                    workflow = UUID(request.path_params['workflow_id'])
                    active = data['active']
                    if type(active) is not bool:
                        raise ValueError()
                except (ValueError, KeyError, TypeError):
                    return error('invalid stop request', 400)
                row = project_sql.set_workflow_stop(db, active, project, workflow).fetchone()
                if not row:
                    return error('workflow not found',404)
                audit(db, 'stop' if active else 'resume', role, account, project)
                return respond({'stop_active':active})
            if path == 'audit':
                rows = access_sql.recent_audit(db).fetchall()
                return respond([
                    {'at': str(at), 'action': action, 'project_id': str(project) if project else None,
                     'actor_role': actor_role, 'actor': actor if role == 'admin' else None}
                    for at, action, project, actor_role, actor in rows
                ])
            if request.method == 'GET':
                rows = project_sql.list_projects(db).fetchall()
                return respond([dict(zip(('id','key','name','git_remote','git_branch'), (str(r[0]), *r[1:]))) for r in rows])
            try:
                key, name, remote, branch = validate_project(data)
                project, workflow = uuid4(), uuid4()
                project_sql.insert_project(db, project, key, name, remote, branch)
                project_sql.insert_workflow(db, project, workflow)
                initialize(db, project)
                audit(db, 'register', role, account, project)
                return respond({'id':str(project),'workflow_id':str(workflow),'status':'registered'}, status_code=201)
            except ValueError:
                return error('invalid project fields', 400)
            except unique_violation:
                db.rollback()
                return error('project already exists', 409)

    return handle
