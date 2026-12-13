"""Account administration, including last-admin protection and session invalidation."""
from __future__ import annotations

from uuid import UUID

from modules.access.domain.account_rules import AccountError, MAX_PASSWORD, ROLES, normalize_username, validate_password


def reset_password(db, actor: UUID, account: UUID, new: str, *, sql, hash_password) -> None:
    """Administrator reset of another account's password; ends that account's sessions."""
    sql.lock_admins(db)
    if sql.actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can reset passwords")
    _, _, _ = sql.lock_account(db, account)
    name = sql.username(db, account)
    validate_password(new, name)
    sql.update_password(db, account, hash_password(new))
    sql.revoke_sessions(db, account)
    sql.audit(db, "account_password_reset", actor, account, "admin")


def set_role(db, actor: UUID, account: UUID, role: str, *, sql) -> None:
    if role not in ROLES:
        raise AccountError("invalid role")
    sql.lock_admins(db)
    if sql.actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can change roles")
    _, current, disabled = sql.lock_account(db, account)
    if current == "admin" and role != "admin" and disabled is None and sql.other_active_admins(db, account) == 0:
        raise AccountError("the last active administrator cannot be demoted")
    sql.update_role(db, account, role)
    sql.revoke_sessions(db, account)  # sessions carry the role they were issued with
    sql.audit(db, "account_role_" + role, actor, account, "admin")


def set_disabled(db, actor: UUID, account: UUID, disabled: bool, *, sql) -> None:
    sql.lock_admins(db)
    if sql.actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can disable or enable accounts")
    _, role, was_disabled = sql.lock_account(db, account)
    if disabled and role == "admin" and was_disabled is None and sql.other_active_admins(db, account) == 0:
        raise AccountError("the last active administrator cannot be disabled")
    sql.update_disabled(db, account, disabled)
    if disabled:
        sql.revoke_sessions(db, account)
    sql.audit(db, "account_disable" if disabled else "account_enable", actor, account, "admin")


def create_first_account(db, data, *, any_account, create_account) -> UUID | None:
    """Allow shared-secret bootstrap only while no individual accounts exist."""
    if any_account(db):
        return None
    return create_account(db, data.get('username'), data.get('password'), data.get('role'))


def create_account(db, username: str, password: str, role: str, actor: UUID | None = None, *,
                   sql, hash_password, new_id) -> UUID:
    """Create an account. `actor` is None only for the first administrator (bootstrap by an operator)."""
    name = normalize_username(username)
    if role not in ROLES:
        raise AccountError("invalid role")
    validate_password(password, name)
    sql.lock_admins(db)
    if actor is not None and sql.actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can create accounts")
    if actor is None and role != "admin":
        raise AccountError("the first account must be an administrator")
    if actor is None and sql.any_account(db):
        raise AccountError("accounts already exist")
    ident = new_id()
    sql.insert_account(db, ident, name, password, role, actor, hash_password)
    sql.audit(db, "account_create", actor, ident, sql.actor_role(db, actor))
    return ident


def authenticate(db, username, password, *, sql, burn, verify_password) -> tuple[UUID, str] | None:
    """Return (account id, role) for valid credentials of an enabled account, else None."""
    try:
        name = normalize_username(username)
    except AccountError:
        burn(str(password))
        return None
    if not isinstance(password, str) or not 0 < len(password) <= MAX_PASSWORD or "\0" in password:
        burn("x")
        return None
    row = sql.credentials(db, name)
    if row is None:
        burn(password)
        return None
    ident, stored, role, disabled = row
    ok = verify_password(password, stored)
    return (ident, role) if ok and disabled is None else None


def change_password(db, account: UUID, current: str, new: str, *, sql, verify_password, hash_password) -> None:
    """Self-service change: needs the current password; ends every session of the account."""
    row = sql.lock_password(db, account)
    if row is None or row[2] is not None or not isinstance(current, str) or not verify_password(current, row[1]):
        raise AccountError("current password is incorrect")
    validate_password(new, row[0])
    sql.update_password(db, account, hash_password(new))
    sql.revoke_sessions(db, account)
    sql.audit(db, "account_password_change", account, account, sql.actor_role(db, account))


def list_accounts(db, *, sql) -> list[dict]:
    rows = sql.list_accounts(db)
    return [
        {"id": ident, "username": name, "role": role, "created_at": created, "disabled": disabled is not None}
        for ident, name, role, created, disabled in rows
    ]
