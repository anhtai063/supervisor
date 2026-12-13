"""Handle account administration within the caller's transaction."""
from uuid import UUID


def account_endpoint(db, request, data, path, role, account, *, accounts, create_first_account, respond, error):
    def fail(exc):
        db.rollback()
        text = str(exc)
        return error(text, 404 if text == 'account not found' else 400)
    try:
        if path == 'accounts' and request.method == 'GET':
            return respond([
                {**entry, 'id': str(entry['id']), 'created_at': str(entry['created_at'])}
                for entry in accounts.list_accounts(db)
            ])
        if not isinstance(data, dict):
            return error('invalid account request', 400)
        if path == 'password':
            if account is None:
                return error('sign in with an individual account', 403)
            accounts.change_password(db, account, data.get('current'), data.get('new'))
            return respond({'changed': True})
        if account is None:
            if path == 'accounts':
                ident = create_first_account(db, data)
                if ident is not None:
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
