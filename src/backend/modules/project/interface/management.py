"""Translate project management requests and responses."""
from uuid import UUID

from modules.project.application import management
from modules.project.domain.management import validate_release_branches


def _release_response(review, main, mode, auto_merge):
    result = {'review_branch': review, 'main_branch': main}
    if mode != 'manual':
        result.update(mode=mode, auto_merge=auto_merge)
    return result


def project_actions(*, project_sql, register, unique_violation, audit, respond, error):
    def release_branches(db, request, data, project, role, account):
        if request.method == 'GET':
            row = management.get_release_branches(db, project, project_sql=project_sql)
            return respond(_release_response(*row) if row else None)
        try:
            review, main = validate_release_branches(data)
        except ValueError as failure:
            return error(str(failure), 400)
        mode, auto = data.get('mode', 'manual'), data.get('auto_merge', False)
        management.save_branches(
            db, project, review, main, role, account, mode=mode, auto_merge=auto,
            project_sql=project_sql, audit=audit,
        )
        return respond(_release_response(review, main, mode, auto))

    def workflow_stop(db, request, data, project, role, account):
        try:
            workflow = UUID(request.path_params['workflow_id'])
            active = data['active']
            if type(active) is not bool:
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            return error('invalid stop request', 400)
        if not management.set_stop(db, project, workflow, active, role, account, project_sql=project_sql, audit=audit):
            return error('workflow not found', 404)
        return respond({'stop_active': active})

    def register_project(db, data, role, account):
        try:
            project, workflow = register(db, data, role, account)
            return respond(
                {'id': str(project), 'workflow_id': str(workflow), 'status': 'registered'},
                status_code=201,
            )
        except ValueError:
            return error('invalid project fields', 400)
        except unique_violation:
            db.rollback()
            return error('project already exists', 409)

    def list_workflows(db, project):
        rows = management.list_workflows(db, project, project_sql=project_sql)
        return respond([{'id':str(i),'stop_active':active} for i,active in rows])

    def project_credentials(db, request, data, project, role, account):
        if request.method == 'GET':
            rows = management.list_credentials(db, project, project_sql=project_sql)
            return respond([{'id':str(i),'role':r,'issued_at':str(t),'revoked':v is not None} for i,r,t,v in rows])
        try:
            result = management.change_project_credential(
                db, project, data, role, account, project_sql=project_sql, audit=audit,
            )
            if result is None:
                return error('credential not found', 404)
        except management.InvalidCredentialRequest:
            return error('invalid credential request', 400)
        return respond(result, sensitive=True)

    def list_projects(db):
        rows = management.list_projects(db, project_sql=project_sql)
        return respond([dict(zip(('id','key','name','git_remote','git_branch'), (str(r[0]), *r[1:]))) for r in rows])

    return release_branches, workflow_stop, register_project, list_workflows, list_projects, project_credentials
