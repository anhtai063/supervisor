"""HTTP adapters for session and credential management."""
from modules.access.application import management


def session_actions(*, connect, accounts, access_sql, secret_login, admin_secret, viewer_secret,
                    audit, respond, error):
    def authorized(request):
        return management.authorized(request.session_token, connect=connect, access_sql=access_sql)

    def login(request, data):
        creds = data if isinstance(data, dict) else {}
        # Behind a reverse proxy restrict forwarded addresses to the trusted proxy.
        source = request.source
        with connect() as db:
            result = management.login(
                db, source, creds, accounts=accounts, access_sql=access_sql, secret_login=secret_login,
                admin_secret=admin_secret, viewer_secret=viewer_secret, audit=audit,
            )
            if result.retry_after:
                return error('too many attempts', 429, retry_after=result.retry_after)
            if result.role is None:
                return error('unauthorized', 401)
        return respond({'ok': True, 'role': result.role}, session_token=result.token)

    def logout(db, request, role, account):
        management.logout(db, request.session_token, role, account, access_sql=access_sql, audit=audit)
        return respond({'ok': True}, end_session=True)

    return authorized, login, logout


def credential_actions(*, access_sql, lock_project, git_remote, vault, vault_keys, audit, respond, error):
    def git_credential_endpoint(db, request, data, project, role, account):
        """Admin-only Git credential vault. A token is accepted in a POST body and is never returned,
        logged or audited; the host always comes from the project's registered remote."""
        if vault_keys is None:
            return error('credential vault is not configured', 503)
        try:
            if request.method == 'GET':
                return respond([
                    {**entry, 'id': str(entry['id']), 'created_at': str(entry['created_at']),
                     'rotated_at': str(entry['rotated_at']) if entry['rotated_at'] else None}
                    for entry in management.list_git_credentials(db, project, vault=vault)
                ])
            if not isinstance(data, dict):
                return error('invalid credential request', 400)
            action = data.get('action')
            if action == 'store':
                ident = management.store_git_credential(
                    db, project, data, account, role, vault=vault, vault_keys=vault_keys,
                    git_remote=git_remote, lock_project=lock_project,
                )
                return respond({'id': str(ident)}, status_code=201)
            if not management.update_git_credential(
                db, project, action, data, account, role, vault=vault, vault_keys=vault_keys,
                lock_project=lock_project,
            ):
                return error('invalid credential request', 400)
            return respond({'ok': True})
        except vault.VaultError as exc:
            db.rollback()
            text = str(exc)
            return error(text, 404 if text == 'credential not found' else 400)
        except (ValueError, TypeError, AttributeError):
            db.rollback()
            return error('invalid credential request', 400)

    def audit_history(db, role):
        entries = management.audit_history(db, role, access_sql=access_sql)
        return respond([
            {**entry, 'at': str(entry['at']),
             'project_id': str(entry['project_id']) if entry['project_id'] else None}
            for entry in entries
        ])

    return git_credential_endpoint, audit_history
def reviewer_provider_action(*, provider, vault_error, vault_keys, allowed_origins, audit, respond, error):
    def handle(db, request, data, role, account):
        if request.method == 'GET':
            return respond({
                **provider.settings(provider.load_row(db)),
                'enabled': vault_keys is not None,
            })
        if vault_keys is None:
            return error('Kho lưu trữ API key chưa được cấu hình.', 503)
        try:
            saved = provider.test_and_save(db, vault_keys, data, allowed_origins)
        except vault_error:
            return error('Không thể truy cập khóa trong kho lưu trữ.', 503)
        except provider.ProviderError as failure:
            return error(str(failure), 400)
        audit(db, 'reviewer_provider_saved', role, account)
        return respond({**saved, 'enabled': True})

    return handle
