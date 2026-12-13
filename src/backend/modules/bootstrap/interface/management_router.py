"""Route management requests and preserve their transaction boundaries."""
from dataclasses import dataclass
from uuid import UUID

from modules.access.interface.management import credential_actions, session_actions
from modules.access.domain.management import ManagementOperation, role_allows
from modules.onboarding.interface.management import onboarding_actions
from modules.onboarding.application.management import automatic_activation_for
from modules.project.interface.management import project_actions
from modules.project.interface.connectors import connector_actions


@dataclass(frozen=True)
class ManagementRequest:
    action: str
    method: str
    path_params: dict
    session_token: str
    source: str


def _management_operation(method, action):
    if action in ('connectors', 'credentials', 'git-credentials', 'accounts', 'manage', 'activation', 'reviewer-provider'):
        return ManagementOperation.ADMINISTRATION
    if action in ('logout', 'password'):
        return ManagementOperation.SELF_SERVICE
    if method == 'GET':
        return ManagementOperation.READ
    return ManagementOperation.ADMINISTRATION


def build_handler(*, connect, unique_violation, admin_secret, viewer_secret, secret_login,
                  origin, portal, vault_keys, catalog, environment_enabled, enqueue_job,
                  respond, error, accounts, vault, access_sql, project_sql,
                  onboarding_sql, setup_jobs, setup_state, environment_catalog, inventory, account_endpoint,
                  register, audit, reviewer_provider_endpoint, devices):
    administer_devices, exchange, device_request = connector_actions(
        devices=devices, project_sql=project_sql, audit=audit, respond=respond, error=error, origin=origin,
    )
    authorized, login, logout = session_actions(
        connect=connect, accounts=accounts, access_sql=access_sql, secret_login=secret_login,
        admin_secret=admin_secret, viewer_secret=viewer_secret, audit=audit, respond=respond, error=error,
    )
    git_credential_endpoint, audit_history = credential_actions(
        access_sql=access_sql, lock_project=project_sql.lock_project, git_remote=project_sql.git_remote,
        vault=vault, vault_keys=vault_keys,
        audit=audit, respond=respond, error=error,
    )
    (
        release_branches, workflow_stop, register_project, list_workflows, list_projects, project_credentials,
    ) = project_actions(
        project_sql=project_sql, register=register,
        unique_violation=unique_violation, audit=audit, respond=respond, error=error,
    )
    (
        portal_activation, environment_profile, cancel_job, invalidate_step, setup_queue,
        setup_snapshot, environment_inventory,
    ) = onboarding_actions(
        onboarding_sql=onboarding_sql, portal=portal, origin=origin,
        environment_enabled=environment_enabled, environment_catalog=environment_catalog,
        catalog=catalog, setup_state=setup_state, setup_jobs=setup_jobs, inventory=inventory,
        enqueue_job=enqueue_job, audit=audit, respond=respond, error=error,
    )

    def project_action(db, request, data, path, role, account):
        try:
            project = UUID(request.path_params['project_id'])
        except (ValueError, KeyError):
            return error('invalid project', 400)
        if not project_sql.exists(db, project):
            return error('project not found', 404)
        if path == 'release-branches':
            return release_branches(db, request, data, project, role, account)
        if path == 'git-credentials':
            return git_credential_endpoint(db, request, data, project, role, account)
        if path == 'connectors':
            return administer_devices(db, request, data, project, role, account)
        if path == 'activation':
            return portal_activation(db, request, data, project, role, account)
        if path == 'environment-profile':
            return environment_profile(db, request, data, project, role, account)
        if path == 'credentials':
            if (request.method == 'POST' and isinstance(data, dict) and data.get('action') == 'issue'
                    and automatic_activation_for(db, project, portal)):
                return error("credentials are managed by automatic activation", 409)
            return project_credentials(db, request, data, project, role, account)
        if path == 'cancel':
            return cancel_job(db, request, project, role, account)
        if path == 'invalidate':
            return invalidate_step(db, data, project, role, account)
        if path == 'jobs':
            return setup_queue(db, request, data, project, role, account)
        if path == 'setup':
            return setup_snapshot(db, project)
        if path == 'workflows':
            return list_workflows(db, project)
        return workflow_stop(db, request, data, project, role, account)

    def handle(request, data):
        path = request.action
        if path in ('start', 'poll') and request.method == 'POST':
            with connect() as db:
                return device_request(db, path, data, request.source)
        if path == 'exchange' and request.method == 'POST':
            with connect() as db:
                return exchange(db, data)
        if path == 'login':
            return login(request, data)
        session = authorized(request)
        if not session:
            return error('unauthorized', 401)
        role, account, username = session
        if not role_allows(role, _management_operation(request.method, path)):
            return error("forbidden", 403)
        with connect() as db:
            if path == 'logout':
                return logout(db, request, role, account)
            if path == 'session':
                return respond({'role': role, **({'username': username} if username else {})})
            if path in ('accounts', 'manage', 'password'):
                return account_endpoint(db, request, data, path, role, account)
            if path == 'environment-catalog':
                return environment_inventory()
            if path == 'reviewer-provider':
                return reviewer_provider_endpoint(db, request, data, role, account)
            if path in ('workflows', 'setup', 'stop', 'credentials', 'git-credentials', 'jobs', 'cancel', 'invalidate',
                        'environment-profile', 'activation', 'release-branches', 'connectors'):
                return project_action(db, request, data, path, role, account)
            if path == 'audit':
                return audit_history(db, role)
            if request.method == 'GET':
                return list_projects(db)
            return register_project(db, data, role, account)

    return handle
