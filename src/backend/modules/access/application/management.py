"""Manage administrator sessions, Git credentials and audit visibility."""
from dataclasses import dataclass
from secrets import token_urlsafe
from uuid import UUID

from modules.access.domain.identity import credential_digest
from modules.access.domain.management import LOGIN_FAILURE_LIMIT, LOGIN_FAILURE_WINDOW, login_retry_after, login_role


@dataclass(frozen=True, repr=False)
class LoginResult:
    role: str | None = None
    token: str | None = None
    retry_after: int | None = None


def authorized(token, *, connect, access_sql):
    """(role, account id, username) for a live session, else None. An account session follows the account:
    disabled accounts and role changes end it immediately."""
    if not token or len(token) > 128:
        return None
    with connect() as db:
        row = access_sql.live_session(db, credential_digest(token))
    if not row:
        return None
    role, account, account_role, disabled, username = row
    if account is None:
        return role, None, None
    return (account_role, account, username) if disabled is None and account_role == role else None


def login(db, source, creds, *, accounts, access_sql, secret_login, admin_secret, viewer_secret, audit):
    def secret_login_allowed():
        return secret_login or not access_sql.active_admin(db)

    # Serialize attempts from one source so concurrent guesses cannot exceed the limit.
    access_sql.lock_login(db, 'login:' + source)
    access_sql.expire_failures(db)
    ages = [float(a) for a, in access_sql.failure_ages(db, source, LOGIN_FAILURE_WINDOW)]
    wait = login_retry_after(ages)
    if wait:
        # Rejected before the secret is checked, so a blocked source learns nothing.
        return LoginResult(retry_after=wait)
    account = None
    if 'username' in creds or 'password' in creds:
        found = accounts.authenticate(db, creds.get('username'), creds.get('password'))
        role, account = (found[1], found[0]) if found else (None, None)
    else:
        role = login_role(creds.get('secret'), admin_secret, viewer_secret) if secret_login_allowed() else None
    if role is None:
        access_sql.record_failure(db, source)
        if len(ages) + 1 >= LOGIN_FAILURE_LIMIT:
            access_sql.audit_lockout(db)
        return LoginResult()
    access_sql.clear_failures(db, source)
    token = token_urlsafe(32)
    access_sql.expire_sessions(db)
    access_sql.create_session(db, credential_digest(token), role, account)
    audit(db, 'login', role, account)
    return LoginResult(role, token)


def logout(db, token, role, account, *, access_sql, audit):
    access_sql.delete_session(db, credential_digest(token))
    audit(db, 'logout', role, account)


def list_git_credentials(db, project, *, vault):
    return vault.list_credentials(db, project)


def store_git_credential(db, project, data, account, role, *, vault, vault_keys, git_remote, lock_project):
    remote = git_remote(db, project)[0]
    return vault.store(db, vault_keys, project, vault.host_of_remote(remote), data.get('username'),
                       data.get('token'), account, role, lock_project=lock_project)


def update_git_credential(db, project, action, data, account, role, *, vault, vault_keys, lock_project):
    ident = UUID(data.get('id'))
    if action == 'rotate':
        vault.rotate(db, vault_keys, project, ident, data.get('token'), data.get('username'),
                     account, role, lock_project=lock_project)
    elif action == 'revoke':
        vault.revoke(db, project, ident, account, role, lock_project=lock_project)
    else:
        return False
    return True


def audit_history(db, role, *, access_sql):
    rows = access_sql.recent_audit(db)
    return [
        {'at': at, 'action': action, 'project_id': project,
         'actor_role': actor_role, 'actor': actor if role == 'admin' else None}
        for at, action, project, actor_role, actor in rows
    ]
