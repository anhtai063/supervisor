"""Login throttling against a disposable PostgreSQL database."""
import os

import pytest

ADMIN = "a" * 40
VIEWER = "v" * 40
ORIGIN = "https://admin.example.test"


def _client(dsn, host):
    from starlette.testclient import TestClient

    from modules.bootstrap.interface.management import build_management

    app = build_management(dsn, ADMIN, ORIGIN, viewer_secret=VIEWER)
    return TestClient(app, base_url=ORIGIN, client=(host, 50000), headers={"Origin": ORIGIN})


def test_repeated_failures_lock_a_source_then_expire():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")

    import psycopg

    from modules.project.infrastructure.project_registry import ProjectRegistry

    ProjectRegistry(dsn).migrate()
    ProjectRegistry(dsn).migrate()
    with psycopg.connect(dsn) as db:
        db.execute("DELETE FROM management_login_failures")
        locked_before = db.execute("SELECT count(*) FROM management_audit WHERE action='login_locked'").fetchone()[0]

    attacker, other = _client(dsn, "203.0.113.7"), _client(dsn, "203.0.113.8")
    for _ in range(5):
        assert attacker.post("/api/admin/login", json={"secret": "wrong"}).status_code == 401
    # Locked: even the correct secret is refused, without being checked.
    blocked = attacker.post("/api/admin/login", json={"secret": ADMIN})
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 900
    assert "supervisor_admin" not in blocked.cookies
    # Another source is unaffected.
    assert other.post("/api/admin/login", json={"secret": ADMIN}).json() == {"ok": True, "role": "admin"}
    # Malformed bodies from a locked source stay locked and do not add failures or audit rows.
    assert attacker.post("/api/admin/login", json=["x"]).status_code == 429
    with psycopg.connect(dsn) as db:
        assert db.execute("SELECT count(*) FROM management_login_failures WHERE source='203.0.113.7'").fetchone()[0] == 5
        locked_after = db.execute("SELECT count(*) FROM management_audit WHERE action='login_locked'").fetchone()[0]
        assert locked_after == locked_before + 1
        # Age the failures past the window: access returns, and success clears the record.
        db.execute("UPDATE management_login_failures SET failed_at = now() - interval '16 minutes' WHERE source='203.0.113.7'")
    assert attacker.post("/api/admin/login", json={"secret": VIEWER}).json() == {"ok": True, "role": "viewer"}
    with psycopg.connect(dsn) as db:
        assert db.execute("SELECT count(*) FROM management_login_failures WHERE source='203.0.113.7'").fetchone()[0] == 0


def test_success_resets_counter_below_limit():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")

    from modules.project.infrastructure.project_registry import ProjectRegistry

    ProjectRegistry(dsn).migrate()
    client = _client(dsn, "198.51.100.9")
    for _ in range(4):
        assert client.post("/api/admin/login", json={"secret": "wrong"}).status_code == 401
    assert client.post("/api/admin/login", json={"secret": ADMIN}).status_code == 200
    for _ in range(4):  # a fresh budget of four more failures is still allowed
        assert client.post("/api/admin/login", json={"secret": "wrong"}).status_code == 401


def test_concurrent_guesses_cannot_exceed_the_limit():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")

    import threading
    from collections import Counter

    import psycopg

    from modules.project.infrastructure.project_registry import ProjectRegistry

    ProjectRegistry(dsn).migrate()
    with psycopg.connect(dsn) as db:
        db.execute("DELETE FROM management_login_failures WHERE source='192.0.2.50'")
    statuses, lock = Counter(), threading.Lock()

    def attempt():
        status = _client(dsn, "192.0.2.50").post("/api/admin/login", json={"secret": "wrong"}).status_code
        with lock:
            statuses[status] += 1

    threads = [threading.Thread(target=attempt) for _ in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert statuses == {401: 5, 429: 25}
    with psycopg.connect(dsn) as db:
        assert db.execute("SELECT count(*) FROM management_login_failures WHERE source='192.0.2.50'").fetchone()[0] == 5
