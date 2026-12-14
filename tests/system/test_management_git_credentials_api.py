"""MP-20-02 slice 2: Git credential vault over the management API (per-test PostgreSQL schema)."""
import os
from uuid import uuid4

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.access.infrastructure import accounts

ADMIN = "a" * 40
VIEWER = "v" * 40
ORIGIN = "https://admin.example.test"
REMOTE = "https://git.example.test/team/repo.git"
PW = "correct horse battery staple"
TOKEN = "glpat-superSecretTokenValue123456"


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

    name = f"gcred_{uuid4().hex[:12]}"
    with psycopg.connect(base, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {name}")
    scoped = make_conninfo(base, options=f"-c search_path={name}")
    migrate_postgres(scoped)
    try:
        yield scoped
    finally:
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f"DROP SCHEMA {name} CASCADE")


@pytest.fixture
def keys(dsn):
    from modules.access.infrastructure import credential_vault as vault

    return vault.Keyring.from_env(vault.new_key_entry("k1"))


def client(dsn, keys, secret=ADMIN, host="203.0.113.1"):
    from starlette.testclient import TestClient
    from modules.bootstrap.interface.management import build_management

    c = TestClient(build_management(dsn, ADMIN, ORIGIN, viewer_secret=VIEWER, vault_keys=keys), base_url=ORIGIN,
                   client=(host, 50000), headers={"Origin": ORIGIN})
    assert c.post("/api/admin/login", json={"secret": secret}).status_code == 200
    return c


def project(c, key="alpha", remote=REMOTE):
    r = c.post("/api/admin/projects", json={"key": key, "name": key, "git_remote": remote, "git_branch": "main"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def url(p):
    return f"/api/admin/projects/{p}/git-credentials"


def test_vault_not_configured_returns_503(dsn):
    c = client(dsn, None)
    p = project(c)
    assert c.get(url(p)).status_code == 503
    assert c.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN}).status_code == 503


def test_store_list_rotate_revoke_never_return_or_log_the_token(dsn, keys):
    import psycopg
    c = client(dsn, keys)
    p = project(c)
    r = c.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN})
    assert r.status_code == 201 and set(r.json()) == {"id"} and TOKEN not in r.text
    ident = r.json()["id"]
    listing = c.get(url(p))
    row = listing.json()[0]
    assert row["host"] == "git.example.test" and row["username"] == "bot" and row["revoked"] is False
    assert TOKEN not in listing.text and "ciphertext" not in listing.text and listing.headers["cache-control"] == "no-store"
    assert c.post(url(p), json={"action": "rotate", "id": ident, "token": TOKEN + "-2"}).json() == {"ok": True}
    assert c.get(url(p)).json()[0]["version"] == 2
    assert c.post(url(p), json={"action": "revoke", "id": ident}).json() == {"ok": True}
    assert c.get(url(p)).json()[0]["revoked"] is True
    with psycopg.connect(dsn) as db:
        stored = db.execute("SELECT ciphertext FROM git_credentials").fetchall()
        assert all(TOKEN.encode() not in bytes(b) for b, in stored)
        actions = [a for a, in db.execute("SELECT action FROM management_audit WHERE action LIKE 'git_credential_%' ORDER BY id")]
        assert actions == ["git_credential_store", "git_credential_rotate", "git_credential_revoke"]
        assert not db.execute("SELECT 1 FROM management_audit WHERE action LIKE %s", (f"%{TOKEN}%",)).fetchone()


def test_host_comes_from_the_project_remote_and_client_host_is_ignored(dsn, keys):
    c = client(dsn, keys)
    p = project(c)
    r = c.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN, "host": "evil.example"})
    assert r.status_code == 201
    assert c.get(url(p)).json()[0]["host"] == "git.example.test"


def test_viewers_and_anonymous_are_denied(dsn, keys):
    admin = client(dsn, keys)
    p = project(admin)
    viewer = client(dsn, keys, secret=VIEWER, host="203.0.113.2")
    assert viewer.get(url(p)).status_code == 403
    assert viewer.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN}).status_code == 403
    from starlette.testclient import TestClient
    from modules.bootstrap.interface.management import build_management
    anon = TestClient(build_management(dsn, ADMIN, ORIGIN, vault_keys=keys), base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert anon.get(url(p)).status_code == 401
    assert anon.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN}).status_code == 401


def test_cross_project_denial(dsn, keys):
    c = client(dsn, keys)
    a, b = project(c, "alpha"), project(c, "beta")
    ident = c.post(url(a), json={"action": "store", "username": "bot", "token": TOKEN}).json()["id"]
    assert c.get(url(b)).json() == []
    assert c.post(url(b), json={"action": "rotate", "id": ident, "token": TOKEN + "-2"}).status_code == 404
    assert c.post(url(b), json={"action": "revoke", "id": ident}).status_code == 404
    assert c.get(url(a)).json()[0]["version"] == 1 and c.get(url(a)).json()[0]["revoked"] is False


@pytest.mark.parametrize("body", [
    {"action": "store", "username": "bot", "token": "short"},
    {"action": "store", "username": "bot", "token": "has space in token value"},
    {"action": "store", "username": "bad name!", "token": TOKEN},
    {"action": "store", "token": TOKEN},
    {"action": "store", "username": "bot"},
    {"action": "rotate", "id": "not-a-uuid", "token": TOKEN},
    {"action": "rotate", "token": TOKEN},
    {"action": "bogus"},
    {},
])
def test_invalid_requests_return_400_without_echoing_the_token(dsn, keys, body):
    c = client(dsn, keys)
    p = project(c)
    r = c.post(url(p), json=body)
    assert r.status_code == 400 and TOKEN not in r.text and "token" not in r.json()["error"].lower().replace("credential", "")


def test_duplicate_active_credential_and_unknown_targets(dsn, keys):
    c = client(dsn, keys)
    p = project(c)
    assert c.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN}).status_code == 201
    dup = c.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN + "-2"})
    assert dup.status_code == 400 and "rotate or revoke" in dup.json()["error"]
    assert c.post(url(p), json={"action": "revoke", "id": str(uuid4())}).status_code == 404
    assert c.get(url(str(uuid4()))).status_code == 404
    assert c.post(url(p), json=[1, 2]).status_code == 400


def test_account_actor_is_recorded_in_the_audit(dsn, keys):
    import psycopg
    boot = client(dsn, keys)
    assert boot.post("/api/admin/accounts", json={"username": "root", "password": PW, "role": "admin"}).status_code == 201
    from starlette.testclient import TestClient
    from modules.bootstrap.interface.management import build_management
    c = TestClient(build_management(dsn, ADMIN, ORIGIN, vault_keys=keys), base_url=ORIGIN, client=("203.0.113.50", 50000), headers={"Origin": ORIGIN})
    assert c.post("/api/admin/login", json={"username": "root", "password": PW}).status_code == 200
    p = project(c)
    assert c.post(url(p), json={"action": "store", "username": "bot", "token": TOKEN}).status_code == 201
    with psycopg.connect(dsn) as db:
        role, actor = db.execute("SELECT actor_role, actor_id FROM management_audit WHERE action='git_credential_store'").fetchone()
        assert role == "admin" and actor is not None
        assert db.execute("SELECT created_by FROM git_credentials").fetchone()[0] == actor
