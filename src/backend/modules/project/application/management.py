"""Project administration within the caller's transaction."""
from secrets import token_urlsafe
from uuid import UUID, uuid4

from modules.access.domain.identity import credential_digest


def get_release_branches(db, project, *, project_sql):
    return project_sql.release_branches(db, project)


def list_workflows(db, project, *, project_sql):
    return project_sql.workflows(db, project)


def list_projects(db, *, project_sql):
    return project_sql.list_projects(db)


def save_branches(db, project, review, main, role, account, *, project_sql, audit):
    saved = project_sql.save_release_branches(db, project, review, main)
    if saved:
        audit(db, 'release_branches', role, account, project)
    return {'review_branch': review, 'main_branch': main}


def set_stop(db, project, workflow, active, role, account, *, project_sql, audit):
    row = project_sql.set_workflow_stop(db, active, project, workflow)
    if not row:
        return False
    audit(db, 'stop' if active else 'resume', role, account, project)
    return True


def create_project(db, data, *, validate_project, project_sql) -> tuple[UUID, UUID]:
    key, name, remote, branch = validate_project(data)
    project, workflow = uuid4(), uuid4()
    project_sql.insert_project(db, project, key, name, remote, branch)
    project_sql.insert_workflow(db, project, workflow)
    return project, workflow


def list_credentials(db, project, *, project_sql):
    return project_sql.credentials(db, project)


class InvalidCredentialRequest(Exception):
    """The requested credential change could not be processed."""


def change_project_credential(db, project, data, role, account, *, project_sql, audit):
    try:
        action, result = _apply_credential_change(db, project, data, project_sql)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise InvalidCredentialRequest() from exc
    if result is not None:
        audit(db, 'credential_' + action, role, account, project)
    return result


def _apply_credential_change(db, project, data, project_sql):
    action = data['action']
    if action == 'issue':
        kind = data['role']
        if kind not in ('agent', 'reviewer'):
            raise ValueError()
        token, ident = token_urlsafe(32), uuid4()
        project_sql.issue_token(db, credential_digest(token), project, kind, ident)
        return action, {'id': str(ident), 'token': token}
    if action == 'revoke':
        ident = UUID(data['id'])
        if not project_sql.revoke_token(db, project, ident):
            return action, None
        return action, {'revoked': True}
    raise ValueError()
