"""MP-20-01 slice 2: individual accounts over the management API (per-test PostgreSQL schema)."""
import os
from uuid import uuid4

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.access.infrastructure import accounts

ADMIN = "a" * 40
VIEWER = "v" * 40
ORIGIN = "https://admin.example.test"
REMOTE = "https://example.test/repo.git"
PW = "correct horse battery staple"


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(accounts, "SCRYPT_N", 2 ** 10)


@pytest.fixture
def dsn():
    base = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not base:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")
    import psycopg
    from psycopg.conninfo import make_conninfo
    from modules.project.infrastructure.project_registry import ProjectRegistry

    name = f"acct_{uuid4().hex[:12]}"
    with psycopg.connect(base, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {name}")
    scoped = make_conninfo(base, options=f"-c search_path={name}")
    migrate_postgres(scoped)
    try:
        yield scoped
    finally:
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f"DROP SCHEMA {name} CASCADE")


def client(dsn, host="203.0.113.1", **kw):
    from starlette.testclient import TestClient
    from modules.bootstrap.interface.management import build_management

    return TestClient(build_management(dsn, ADMIN, ORIGIN, viewer_secret=VIEWER, **kw), base_url=ORIGIN,
                      client=(host, 50000), headers={"Origin": ORIGIN})


def secret_login(dsn, secret=ADMIN, host="203.0.113.1", **kw):
    c = client(dsn, host, **kw)
    assert c.post("/api/admin/login", json={"secret": secret}).status_code == 200
    return c


def account_login(dsn, username, password=PW, host="203.0.113.50", **kw):
    c = client(dsn, host, **kw)
    response = c.post("/api/admin/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return c


def bootstrap(dsn):
    boot = secret_login(dsn)
    assert boot.post("/api/admin/accounts", json={"username": "root", "password": PW, "role": "admin"}).status_code == 201
    return account_login(dsn, "root")


def make(admin, username, role, password=PW):
    response = admin.post("/api/admin/accounts", json={"username": username, "password": password, "role": role})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_shared_secret_can_only_bootstrap_the_first_administrator(dsn):
    boot = secret_login(dsn)
    assert boot.post("/api/admin/accounts", json={"username": "root", "password": PW, "role": "viewer"}).status_code == 400
    assert boot.post("/api/admin/accounts", json={"username": "root", "password": PW, "role": "admin"}).status_code == 201
    assert boot.post("/api/admin/accounts", json={"username": "second", "password": PW, "role": "admin"}).status_code == 403
    assert boot.post("/api/admin/password", json={"current": PW, "new": PW + "x"}).status_code == 403
    viewer_secret = secret_login(dsn, VIEWER, "203.0.113.2")
    assert viewer_secret.get("/api/admin/accounts").status_code == 403
    assert viewer_secret.post("/api/admin/accounts", json={"username": "x-user", "password": PW, "role": "admin"}).status_code == 403


def test_account_login_session_and_failures(dsn):
    admin = bootstrap(dsn)
    assert admin.get("/api/admin/session").json() == {"role": "admin", "username": "root"}
    other = client(dsn, "203.0.113.60")
    for bad in ({"username": "root", "password": "wrong-password-123"}, {"username": "ghost", "password": PW},
                {"username": "root"}, {"username": 5, "password": PW}, {"password": PW}):
        response = other.post("/api/admin/login", json=bad)
        assert response.status_code == 401 and "supervisor_admin" not in response.cookies
    for _ in range(4):
        other.post("/api/admin/login", json={"username": "root", "password": "wrong-password-123"})
    blocked = other.post("/api/admin/login", json={"username": "root", "password": PW})
    assert blocked.status_code == 429, "account sign-ins share the per-source throttle"
    assert admin.get("/api/admin/accounts").json()[0]["username"] == "root"
    assert "password" not in admin.get("/api/admin/accounts").text


def test_roles_are_enforced_for_account_sessions(dsn):
    admin = bootstrap(dsn)
    make(admin, "vera", "viewer")
    viewer = account_login(dsn, "vera", host="203.0.113.51")
    assert viewer.get("/api/admin/projects").status_code == 200
    assert viewer.post("/api/admin/projects", json={"key": "beta", "name": "B", "git_remote": REMOTE, "git_branch": "main"}).status_code == 403
    assert viewer.get("/api/admin/accounts").status_code == 403
    assert viewer.post("/api/admin/accounts", json={"username": "evil", "password": PW, "role": "admin"}).status_code == 403
    target = admin.get("/api/admin/accounts").json()[0]["id"]
    assert viewer.post(f"/api/admin/accounts/{target}/manage", json={"action": "disable"}).status_code == 403
    assert admin.post("/api/admin/accounts", json={"username": "vera", "password": PW, "role": "viewer"}).status_code == 400


def test_disabling_or_demoting_ends_the_live_session_immediately(dsn):
    admin = bootstrap(dsn)
    vera, olga = make(admin, "vera", "viewer"), make(admin, "olga", "admin")
    viewer = account_login(dsn, "vera", host="203.0.113.51")
    other = account_login(dsn, "olga", host="203.0.113.52")
    assert viewer.get("/api/admin/session").status_code == 200 and other.get("/api/admin/accounts").status_code == 200
    assert admin.post(f"/api/admin/accounts/{vera}/manage", json={"action": "disable"}).json() == {"ok": True}
    assert viewer.get("/api/admin/session").status_code == 401
    assert client(dsn, "203.0.113.53").post("/api/admin/login", json={"username": "vera", "password": PW}).status_code == 401
    assert admin.post(f"/api/admin/accounts/{olga}/manage", json={"action": "role", "role": "viewer"}).status_code == 200
    assert other.get("/api/admin/session").status_code == 401
    again = account_login(dsn, "olga", host="203.0.113.54")
    assert again.get("/api/admin/session").json()["role"] == "viewer" and again.get("/api/admin/accounts").status_code == 403


def test_management_actions_validate_input_and_protect_the_last_administrator(dsn):
    admin = bootstrap(dsn)
    root = admin.get("/api/admin/accounts").json()[0]["id"]
    for body in ({"action": "disable"}, {"action": "role", "role": "viewer"}):
        assert admin.post(f"/api/admin/accounts/{root}/manage", json=body).status_code == 400
    assert admin.post(f"/api/admin/accounts/{root}/manage", json={"action": "delete"}).status_code == 400
    assert admin.post(f"/api/admin/accounts/not-a-uuid/manage", json={"action": "disable"}).status_code == 400
    assert admin.post(f"/api/admin/accounts/{uuid4()}/manage", json={"action": "disable"}).status_code == 404
    assert admin.post("/api/admin/accounts", json=[1]).status_code == 400
    assert admin.post("/api/admin/accounts", json={"username": "x", "password": PW, "role": "admin"}).status_code == 400
    assert admin.get("/api/admin/session").status_code == 200


def test_password_change_and_reset_end_sessions(dsn):
    admin = bootstrap(dsn)
    vera = make(admin, "vera", "viewer")
    viewer = account_login(dsn, "vera", host="203.0.113.51")
    assert viewer.post("/api/admin/password", json={"current": "wrong-password-123", "new": PW + "2"}).status_code == 400
    assert viewer.post("/api/admin/password", json={"current": PW, "new": PW + "2"}).json() == {"changed": True}
    assert viewer.get("/api/admin/session").status_code == 401
    viewer = account_login(dsn, "vera", PW + "2", host="203.0.113.55")
    assert admin.post(f"/api/admin/accounts/{vera}/manage", json={"action": "reset_password", "password": PW + "3"}).status_code == 200
    assert viewer.get("/api/admin/session").status_code == 401
    account_login(dsn, "vera", PW + "3", host="203.0.113.56")


def test_existing_actions_are_attributed_to_the_signed_in_account(dsn):
    import psycopg

    admin = bootstrap(dsn)
    project = admin.post("/api/admin/projects", json={"key": "alpha", "name": "Alpha", "git_remote": REMOTE, "git_branch": "main"}).json()
    admin.post(f"/api/admin/projects/{project['id']}/workflows/{project['workflow_id']}/stop", json={"active": True})
    admin.post(f"/api/admin/projects/{project['id']}/credentials", json={"action": "issue", "role": "agent"})
    assert admin.post("/api/admin/logout", json={}).status_code == 200
    with psycopg.connect(dsn) as db:
        root = db.execute("SELECT id FROM management_accounts WHERE username='root'").fetchone()[0]
        rows = dict(db.execute("SELECT action, actor_id FROM management_audit WHERE action IN ('register','stop','credential_issue','logout','login')"
                               " AND actor_id IS NOT NULL").fetchall())
    assert rows == {a: root for a in ("register", "stop", "credential_issue", "logout", "login")}
    assert all("password" not in str(row) for row in rows)


def test_shared_secrets_can_be_retired_but_never_lock_everyone_out(dsn):
    # Without any active administrator account the secret still works, so a fresh install is not locked out.
    boot = secret_login(dsn, secret_login=False)
    assert boot.post("/api/admin/accounts", json={"username": "root", "password": PW, "role": "admin"}).status_code == 201
    refused = client(dsn, "203.0.113.9", secret_login=False)
    assert refused.post("/api/admin/login", json={"secret": ADMIN}).status_code == 401
    assert refused.post("/api/admin/login", json={"secret": VIEWER}).status_code == 401
    account_login(dsn, "root", secret_login=False)
    # Existing secret behaviour is unchanged while the retirement switch is off.
    assert secret_login(dsn, ADMIN, "203.0.113.10").get("/api/admin/session").json() == {"role": "admin"}
