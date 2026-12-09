"""Individual management accounts: scrypt password storage, roles, lifecycle and session revocation.

Functions take an open psycopg connection and run in its transaction; the caller commits. Nothing here
returns or logs a password or hash. Not wired into the HTTP API yet (MP-20-01 slice 2).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
from uuid import UUID, uuid4

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
_MAX_N = 2 ** 20
_USERNAME = re.compile(r"[a-z][a-z0-9._-]{2,63}")
MIN_PASSWORD, MAX_PASSWORD = 12, 256
ROLES = ("admin", "viewer")


class AccountError(ValueError):
    """A rejected account operation; the message is safe to show to an administrator."""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=256 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return "$".join(("scrypt", str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P), _b64(salt),
                     _b64(_derive(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P))))


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        if scheme != "scrypt" or not (2 <= n <= _MAX_N) or n & (n - 1) or not (1 <= r <= 32) or not (1 <= p <= 16):
            return False
        actual = _derive(password, base64.b64decode(salt, validate=True), n, r, p)
        return hmac.compare_digest(actual, base64.b64decode(expected, validate=True))
    except (ValueError, TypeError):
        return False


_dummy = None


def _burn(password: str) -> None:
    """Spend the cost of a verification so unknown and disabled users are not distinguishable by time."""
    global _dummy
    if _dummy is None:
        _dummy = hash_password("placeholder-not-a-credential")
    verify_password(password, _dummy)


def normalize_username(username) -> str:
    name = username.strip().lower() if isinstance(username, str) else ""
    if not _USERNAME.fullmatch(name):
        raise AccountError("username must be 3-64 characters: lowercase letters, digits, . _ -, starting with a letter")
    return name


def validate_password(password, username: str = "") -> str:
    if not isinstance(password, str) or "\0" in password:
        raise AccountError("invalid password")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"password must be {MIN_PASSWORD}-{MAX_PASSWORD} characters")
    if username and username in password.lower():
        raise AccountError("password must not contain the username")
    if len(set(password)) < 5:
        raise AccountError("password is too repetitive")
    return password


def _audit(db, action: str, actor: UUID | None, subject: UUID | None, actor_role: str | None = None) -> None:
    db.execute("INSERT INTO management_audit(action, actor_role, actor_id, subject_id) VALUES (%s, %s, %s, %s)",
               (action, actor_role, actor, subject))


def _actor_role(db, actor: UUID | None) -> str | None:
    if actor is None:
        return None
    row = db.execute("SELECT role FROM management_accounts WHERE id=%s", (actor,)).fetchone()
    return row[0] if row else None


def revoke_sessions(db, account: UUID) -> int:
    return db.execute("DELETE FROM management_sessions WHERE account_id=%s", (account,)).rowcount


def _lock_admins(db) -> None:
    db.execute("SELECT pg_advisory_xact_lock(hashtext('management-accounts-admins'))")


def _other_active_admins(db, account: UUID) -> int:
    return db.execute("SELECT count(*) FROM management_accounts WHERE role='admin' AND disabled_at IS NULL AND id<>%s",
                      (account,)).fetchone()[0]


def _get(db, account: UUID):
    row = db.execute("SELECT id, role, disabled_at FROM management_accounts WHERE id=%s FOR UPDATE", (account,)).fetchone()
    if row is None:
        raise AccountError("account not found")
    return row


def create_account(db, username: str, password: str, role: str, actor: UUID | None = None) -> UUID:
    """Create an account. `actor` is None only for the first administrator (bootstrap by an operator)."""
    from psycopg.errors import UniqueViolation
    name = normalize_username(username)
    if role not in ROLES:
        raise AccountError("invalid role")
    validate_password(password, name)
    _lock_admins(db)
    if actor is not None and _actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can create accounts")
    if actor is None and role != "admin":
        raise AccountError("the first account must be an administrator")
    if actor is None and db.execute("SELECT 1 FROM management_accounts LIMIT 1").fetchone():
        raise AccountError("accounts already exist")
    ident = uuid4()
    try:
        with db.transaction():
            db.execute("INSERT INTO management_accounts(id, username, password_hash, role, created_by) VALUES (%s,%s,%s,%s,%s)",
                       (ident, name, hash_password(password), role, actor))
    except UniqueViolation:
        raise AccountError("username already exists") from None
    _audit(db, "account_create", actor, ident, _actor_role(db, actor))
    return ident


def authenticate(db, username, password) -> tuple[UUID, str] | None:
    """Return (account id, role) for valid credentials of an enabled account, else None."""
    try:
        name = normalize_username(username)
    except AccountError:
        _burn(str(password))
        return None
    if not isinstance(password, str) or not 0 < len(password) <= MAX_PASSWORD or "\0" in password:
        _burn("x")
        return None
    row = db.execute("SELECT id, password_hash, role, disabled_at FROM management_accounts WHERE username=%s", (name,)).fetchone()
    if row is None:
        _burn(password)
        return None
    ident, stored, role, disabled = row
    ok = verify_password(password, stored)
    return (ident, role) if ok and disabled is None else None


def change_password(db, account: UUID, current: str, new: str) -> None:
    """Self-service change: needs the current password; ends every session of the account."""
    row = db.execute("SELECT username, password_hash, disabled_at FROM management_accounts WHERE id=%s FOR UPDATE", (account,)).fetchone()
    if row is None or row[2] is not None or not isinstance(current, str) or not verify_password(current, row[1]):
        raise AccountError("current password is incorrect")
    validate_password(new, row[0])
    db.execute("UPDATE management_accounts SET password_hash=%s, password_changed_at=now() WHERE id=%s", (hash_password(new), account))
    revoke_sessions(db, account)
    _audit(db, "account_password_change", account, account, _actor_role(db, account))


def reset_password(db, actor: UUID, account: UUID, new: str) -> None:
    """Administrator reset of another account's password; ends that account's sessions."""
    _lock_admins(db)
    if _actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can reset passwords")
    _, _, _ = _get(db, account)
    name = db.execute("SELECT username FROM management_accounts WHERE id=%s", (account,)).fetchone()[0]
    validate_password(new, name)
    db.execute("UPDATE management_accounts SET password_hash=%s, password_changed_at=now() WHERE id=%s", (hash_password(new), account))
    revoke_sessions(db, account)
    _audit(db, "account_password_reset", actor, account, "admin")


def set_role(db, actor: UUID, account: UUID, role: str) -> None:
    if role not in ROLES:
        raise AccountError("invalid role")
    _lock_admins(db)
    if _actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can change roles")
    _, current, disabled = _get(db, account)
    if current == "admin" and role != "admin" and disabled is None and _other_active_admins(db, account) == 0:
        raise AccountError("the last active administrator cannot be demoted")
    db.execute("UPDATE management_accounts SET role=%s WHERE id=%s", (role, account))
    revoke_sessions(db, account)  # sessions carry the role they were issued with
    _audit(db, "account_role_" + role, actor, account, "admin")


def set_disabled(db, actor: UUID, account: UUID, disabled: bool) -> None:
    _lock_admins(db)
    if _actor_role(db, actor) != "admin":
        raise AccountError("only an administrator can disable or enable accounts")
    _, role, was_disabled = _get(db, account)
    if disabled and role == "admin" and was_disabled is None and _other_active_admins(db, account) == 0:
        raise AccountError("the last active administrator cannot be disabled")
    db.execute("UPDATE management_accounts SET disabled_at=CASE WHEN %s THEN COALESCE(disabled_at, now()) ELSE NULL END WHERE id=%s",
               (disabled, account))
    if disabled:
        revoke_sessions(db, account)
    _audit(db, "account_disable" if disabled else "account_enable", actor, account, "admin")


def list_accounts(db) -> list[dict]:
    rows = db.execute("SELECT id, username, role, created_at, disabled_at FROM management_accounts ORDER BY username").fetchall()
    return [{"id": str(i), "username": u, "role": r, "created_at": str(c), "disabled": d is not None} for i, u, r, c, d in rows]
