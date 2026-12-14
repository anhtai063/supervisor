"""MP-20-01 slice 1: account storage, lifecycle and session revocation (PostgreSQL for the DB tests)."""
import os
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

import pytest

from modules.access.domain.account_rules import AccountError, normalize_username, validate_password
from modules.access.infrastructure import accounts as passwords
from modules.access.application import account_management
from modules.access.infrastructure import account_queries
from testkit.schema import migrate_postgres

GOOD = "correct horse battery staple"


# Wire the real Access operations against the caller's open transaction.
accounts = SimpleNamespace(
    create_account=partial(account_management.create_account, sql=account_queries,
                           hash_password=passwords.hash_password, new_id=uuid4),
    authenticate=partial(account_management.authenticate, sql=account_queries,
                         burn=passwords.burn_password_check, verify_password=passwords.verify_password),
    change_password=partial(account_management.change_password, sql=account_queries,
                            verify_password=passwords.verify_password, hash_password=passwords.hash_password),
    reset_password=partial(account_management.reset_password, sql=account_queries,
                           hash_password=passwords.hash_password),
    set_role=partial(account_management.set_role, sql=account_queries),
    set_disabled=partial(account_management.set_disabled, sql=account_queries),
    list_accounts=partial(account_management.list_accounts, sql=account_queries),
)


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(passwords, "SCRYPT_N", 2 ** 10)


def test_hash_is_salted_verifiable_and_hides_the_password():
    a, b = passwords.hash_password(GOOD), passwords.hash_password(GOOD)
    assert a != b and GOOD not in a and a.startswith("scrypt$")
    assert passwords.verify_password(GOOD, a) and not passwords.verify_password(GOOD + "x", a)
    for broken in ("", "scrypt$1$8$1$AA$AA", "md5$x", "scrypt$99999999$8$1$AAAA$AAAA", a.rsplit("$", 1)[0], a + "!"):
        assert not passwords.verify_password(GOOD, broken)


@pytest.mark.parametrize("bad", ["", "short", "a" * 300, "aaaaaaaaaaaaaaaa", "has\0nul-character-x", "alice-password-1", None, 12345678901234])
def test_weak_or_malformed_passwords_are_rejected(bad):
    with pytest.raises(AccountError):
        validate_password(bad, "alice")


@pytest.mark.parametrize("bad", ["ab", "1abc", "Has Space", "x" * 65, "", None, "a/b"])
def test_username_rules(bad):
    with pytest.raises(AccountError):
        normalize_username(bad)
    assert normalize_username("  Alice.Smith ") == "alice.smith"


@pytest.fixture()
def db():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required")
    import psycopg
    migrate_postgres(dsn)
    with psycopg.connect(dsn) as conn:
        conn.execute("DELETE FROM management_sessions")
        conn.execute("DELETE FROM management_audit WHERE actor_id IS NOT NULL OR subject_id IS NOT NULL")
        conn.execute("DELETE FROM management_accounts")
        yield conn
        conn.rollback()


def _session(db, account, role):
    db.execute("INSERT INTO management_sessions(digest, expires_at, role, account_id) VALUES (%s, now()+interval '1 hour', %s, %s)",
               (os.urandom(32), role, account))


def _sessions(db, account):
    return db.execute("SELECT count(*) FROM management_sessions WHERE account_id=%s", (account,)).fetchone()[0]


def test_bootstrap_create_and_authenticate(db):
    admin = accounts.create_account(db, "Root", GOOD, "admin")
    assert accounts.authenticate(db, "root", GOOD) == (admin, "admin")
    assert accounts.authenticate(db, "ROOT", GOOD) == (admin, "admin")
    assert accounts.authenticate(db, "root", GOOD + "x") is None and accounts.authenticate(db, "nobody", GOOD) is None
    assert accounts.authenticate(db, None, GOOD) is None and accounts.authenticate(db, "root", "") is None
    stored = db.execute("SELECT password_hash FROM management_accounts WHERE id=%s", (admin,)).fetchone()[0]
    assert GOOD not in stored
    with pytest.raises(AccountError):  # bootstrap works once; afterwards an administrator creates accounts
        accounts.create_account(db, "second", GOOD, "admin")
    with pytest.raises(AccountError):
        accounts.create_account(db, "other", GOOD, "viewer")


def test_first_account_must_be_an_administrator(db):
    with pytest.raises(AccountError):
        accounts.create_account(db, "viewer1", GOOD, "viewer")


def test_only_administrators_manage_accounts_and_duplicates_are_refused(db):
    admin = accounts.create_account(db, "root", GOOD, "admin")
    viewer = accounts.create_account(db, "vera", GOOD + "1", "viewer", actor=admin)
    with pytest.raises(AccountError, match="already exists"):
        accounts.create_account(db, "VERA", GOOD, "viewer", actor=admin)
    for call in (lambda: accounts.create_account(db, "new-one", GOOD, "viewer", actor=viewer),
                 lambda: accounts.reset_password(db, viewer, admin, GOOD + "2"),
                 lambda: accounts.set_role(db, viewer, admin, "viewer"),
                 lambda: accounts.set_disabled(db, viewer, admin, True),
                 lambda: accounts.create_account(db, "ghost-x", GOOD, "viewer", actor=uuid4())):
        with pytest.raises(AccountError):
            call()
    assert [a["username"] for a in accounts.list_accounts(db)] == ["root", "vera"]
    assert "password" not in str(accounts.list_accounts(db))


def test_disable_ends_sessions_blocks_login_and_enable_restores(db):
    admin = accounts.create_account(db, "root", GOOD, "admin")
    viewer = accounts.create_account(db, "vera", GOOD + "1", "viewer", actor=admin)
    _session(db, viewer, "viewer"); _session(db, viewer, "viewer"); _session(db, admin, "admin")
    accounts.set_disabled(db, admin, viewer, True)
    assert _sessions(db, viewer) == 0 and _sessions(db, admin) == 1
    assert accounts.authenticate(db, "vera", GOOD + "1") is None
    accounts.set_disabled(db, admin, viewer, False)
    assert accounts.authenticate(db, "vera", GOOD + "1") == (viewer, "viewer")


def test_password_change_and_reset_revoke_sessions(db):
    admin = accounts.create_account(db, "root", GOOD, "admin")
    viewer = accounts.create_account(db, "vera", GOOD + "1", "viewer", actor=admin)
    _session(db, viewer, "viewer")
    with pytest.raises(AccountError):
        accounts.change_password(db, viewer, "wrong-current-password", GOOD + "2")
    assert _sessions(db, viewer) == 1
    accounts.change_password(db, viewer, GOOD + "1", GOOD + "2")
    assert _sessions(db, viewer) == 0
    assert accounts.authenticate(db, "vera", GOOD + "1") is None and accounts.authenticate(db, "vera", GOOD + "2")
    _session(db, viewer, "viewer")
    accounts.reset_password(db, admin, viewer, GOOD + "3")
    assert _sessions(db, viewer) == 0 and accounts.authenticate(db, "vera", GOOD + "3")
    with pytest.raises(AccountError):
        accounts.reset_password(db, admin, viewer, "short")


def test_role_change_revokes_sessions_and_last_admin_is_protected(db):
    admin = accounts.create_account(db, "root", GOOD, "admin")
    other = accounts.create_account(db, "olga", GOOD + "1", "admin", actor=admin)
    _session(db, other, "admin")
    accounts.set_role(db, admin, other, "viewer")
    assert _sessions(db, other) == 0 and accounts.authenticate(db, "olga", GOOD + "1") == (other, "viewer")
    with pytest.raises(AccountError, match="last active administrator"):
        accounts.set_role(db, admin, admin, "viewer")
    with pytest.raises(AccountError, match="last active administrator"):
        accounts.set_disabled(db, admin, admin, True)
    accounts.set_role(db, admin, other, "admin")
    accounts.set_disabled(db, other, admin, True)  # allowed: another active administrator remains
    with pytest.raises(AccountError, match="last active administrator"):
        accounts.set_disabled(db, other, other, True)


def test_every_change_is_audited_with_actor_and_subject_and_no_secret(db):
    admin = accounts.create_account(db, "root", GOOD, "admin")
    viewer = accounts.create_account(db, "vera", GOOD + "1", "viewer", actor=admin)
    accounts.reset_password(db, admin, viewer, GOOD + "2")
    accounts.set_disabled(db, admin, viewer, True)
    rows = db.execute("SELECT action, actor_id, subject_id, actor_role FROM management_audit WHERE subject_id IS NOT NULL ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["account_create", "account_create", "account_password_reset", "account_disable"]
    assert rows[1][1:] == (admin, viewer, "admin") and rows[2][1:] == (admin, viewer, "admin")
    assert GOOD not in str(rows)
