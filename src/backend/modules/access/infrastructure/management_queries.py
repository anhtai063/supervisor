"""Admin access queries. The caller owns the connection, locks and transaction."""


def live_session(db, token_digest):
    return db.execute('''SELECT s.role, s.account_id, a.role, a.disabled_at, a.username
                FROM management_sessions s LEFT JOIN management_accounts a ON a.id=s.account_id
                WHERE s.digest=%s AND s.expires_at>now()''', (token_digest,))


def active_admin(db):
    return db.execute("SELECT 1 FROM management_accounts WHERE role='admin' AND disabled_at IS NULL LIMIT 1")


def audit(db, action, project, role, account):
    return db.execute('INSERT INTO management_audit(action,project_id,actor_role,actor_id) VALUES (%s,%s,%s,%s)', (action, project, role, account))


def any_account(db):
    return db.execute('SELECT 1 FROM management_accounts LIMIT 1')


def lock_login(db, lock_name):
    return db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (lock_name,))


def expire_failures(db):
    return db.execute("DELETE FROM management_login_failures WHERE failed_at < now() - interval '1 day'")


def failure_ages(db, source, window):
    return db.execute('SELECT extract(epoch FROM clock_timestamp() - failed_at) FROM management_login_failures WHERE source=%s AND failed_at > clock_timestamp() - make_interval(secs => %s)', (source, window))


def record_failure(db, source):
    return db.execute('INSERT INTO management_login_failures(source,failed_at) VALUES (%s,clock_timestamp())', (source,))


def audit_lockout(db):
    return db.execute("INSERT INTO management_audit(action) VALUES ('login_locked')")


def clear_failures(db, source):
    return db.execute('DELETE FROM management_login_failures WHERE source=%s', (source,))


def expire_sessions(db):
    return db.execute('DELETE FROM management_sessions WHERE expires_at<=now()')


def create_session(db, token_digest, role, account):
    return db.execute("INSERT INTO management_sessions(digest,expires_at,role,account_id) VALUES (%s, now()+interval '8 hours',%s,%s)", (token_digest, role, account))


def delete_session(db, token_digest):
    return db.execute('DELETE FROM management_sessions WHERE digest=%s', (token_digest,))


def credentials(db, project):
    return db.execute('SELECT credential_id,role,issued_at,revoked_at FROM project_tokens WHERE project_id=%s AND credential_id IS NOT NULL ORDER BY issued_at DESC', (project,))


def issue_token(db, token_digest, project, kind, ident):
    return db.execute('INSERT INTO project_tokens(digest,project_id,role,credential_id) VALUES (%s,%s,%s,%s)', (token_digest, project, kind, ident))


def revoke_token(db, project, ident):
    return db.execute('UPDATE project_tokens SET revoked_at=now() WHERE project_id=%s AND credential_id=%s AND revoked_at IS NULL RETURNING credential_id', (project, ident))


def recent_audit(db):
    return db.execute('''
                    SELECT e.occurred_at, e.action, e.project_id, e.actor_role, a.username
                    FROM management_audit e LEFT JOIN management_accounts a ON a.id=e.actor_id
                    ORDER BY e.id DESC LIMIT 100
                ''')
