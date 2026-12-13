"""PostgreSQL account statements. The caller owns the transaction."""
from __future__ import annotations

from uuid import UUID

from modules.access.domain.account_rules import AccountError
from modules.access.infrastructure.management_queries import any_account as any_account


def audit(db, action: str, actor: UUID | None, subject: UUID | None, actor_role: str | None = None) -> None:
    db.execute("INSERT INTO management_audit(action, actor_role, actor_id, subject_id) VALUES (%s, %s, %s, %s)",
               (action, actor_role, actor, subject))


def actor_role(db, actor: UUID | None) -> str | None:
    if actor is None:
        return None
    row = db.execute("SELECT role FROM management_accounts WHERE id=%s", (actor,)).fetchone()
    return row[0] if row else None


def revoke_sessions(db, account: UUID) -> int:
    return db.execute("DELETE FROM management_sessions WHERE account_id=%s", (account,)).rowcount


def lock_admins(db) -> None:
    db.execute("SELECT pg_advisory_xact_lock(hashtext('management-accounts-admins'))")


def other_active_admins(db, account: UUID) -> int:
    return db.execute("SELECT count(*) FROM management_accounts WHERE role='admin' AND disabled_at IS NULL AND id<>%s",
                      (account,)).fetchone()[0]


def lock_account(db, account: UUID):
    row = db.execute("SELECT id, role, disabled_at FROM management_accounts WHERE id=%s FOR UPDATE", (account,)).fetchone()
    if row is None:
        raise AccountError("account not found")
    return row


def username(db, account: UUID) -> str:
    return db.execute("SELECT username FROM management_accounts WHERE id=%s", (account,)).fetchone()[0]


def update_password(db, account: UUID, password_hash: str) -> None:
    db.execute("UPDATE management_accounts SET password_hash=%s, password_changed_at=now() WHERE id=%s", (password_hash, account))


def update_role(db, account: UUID, role: str) -> None:
    db.execute("UPDATE management_accounts SET role=%s WHERE id=%s", (role, account))


def update_disabled(db, account: UUID, disabled: bool) -> None:
    db.execute("UPDATE management_accounts SET disabled_at=CASE WHEN %s THEN COALESCE(disabled_at, now()) ELSE NULL END WHERE id=%s",
               (disabled, account))


def insert_account(db, ident, name, password, role, actor, hash_password):
    from psycopg.errors import UniqueViolation

    try:
        with db.transaction():
            db.execute("INSERT INTO management_accounts(id, username, password_hash, role, created_by) VALUES (%s,%s,%s,%s,%s)",
                       (ident, name, hash_password(password), role, actor))
    except UniqueViolation:
        raise AccountError("username already exists") from None


def credentials(db, name):
    return db.execute("SELECT id, password_hash, role, disabled_at FROM management_accounts WHERE username=%s", (name,)).fetchone()


def lock_password(db, account):
    return db.execute("SELECT username, password_hash, disabled_at FROM management_accounts WHERE id=%s FOR UPDATE", (account,)).fetchone()


def list_accounts(db):
    return db.execute("SELECT id, username, role, created_at, disabled_at FROM management_accounts ORDER BY username").fetchall()
