"""Connector grants, workflow isolation and one-use exchange on real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
from starlette.testclient import TestClient

from modules.access.domain.identity import credential_digest
from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.bootstrap.interface.management import build_management
from modules.project.infrastructure.onboarding_queries import lock_credential_digest
from modules.project.infrastructure.project_registry import ProjectRegistry
from tests.test_management_api import ADMIN, ORIGIN, REMOTE, VIEWER, _login, _register

EXCHANGE = "/api/connector/exchange"


def test_device_initiated_pairing(schema_dsn, monkeypatch):
    import secrets
    from unittest.mock import Mock
    from modules.bootstrap.interface.server import Config, build_app

    migrate_postgres(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    project = _register(admin, "device-flow")
    monkeypatch.setenv("SUPERVISOR_POSTGRES_DSN", schema_dsn)
    monkeypatch.setenv("SUPERVISOR_ADMIN_SECRET", ADMIN)
    monkeypatch.setenv("SUPERVISOR_ADMIN_ORIGIN", ORIGIN)
    app = build_app(Config(host="127.0.0.1", port=8765), managed_router=Mock())
    desktop = TestClient(app, base_url=ORIGIN)
    base = "/api/connector/device/"
    poll = {"code": "K2RH7P", "device_secret": secrets.token_urlsafe(32)}
    start = {**poll, "name": "Desktop smoke", "git_remote": REMOTE}
    assert desktop.post(base + "start", json=start).status_code in (200, 201)
    assert desktop.post(base + "poll", json=poll).status_code == 202
    url = f"/api/admin/projects/{project['id']}/connectors"
    approval = {"action": "approve", "workflow_id": project["workflow_id"], "code": poll["code"]}
    assert desktop.post(url, json=approval).status_code in (401, 403)
    assert admin.post(url, json=approval).is_success
    assert desktop.post(base + "poll", json={**poll, "device_secret": secrets.token_urlsafe(32)}).is_client_error
    linked = desktop.post(base + "poll", json=poll)
    assert linked.is_success
    binding = linked.json()
    assert binding["workflow_id"] == project["workflow_id"]
    assert ProjectRegistry(schema_dsn).resolve_agent_workflow(binding["token"], binding["workflow_id"])
    assert desktop.post(base + "poll", json=poll).is_client_error
    retry = {**poll, "code": "Z3T7PA"}
    assert desktop.post(base + "start", json={**start, **retry}).is_success
    assert admin.post(url, json={**approval, "code": retry["code"]}).is_success
    stop = f"/api/admin/projects/{project['id']}/workflows/{project['workflow_id']}/stop"
    for active in (True, False):
        assert admin.post(stop, json={"active": active}).is_success
    assert desktop.post(base + "poll", json=retry).is_client_error


def test_exchange_requires_https_and_json_without_database():
    app = build_management("unused", ADMIN, ORIGIN)
    client = TestClient(app, base_url=ORIGIN)
    assert client.post("http://admin.example.test" + EXCHANGE, json={}).status_code == 403
    assert client.post(EXCHANGE, content=b"bad").status_code == 403
    assert client.post(EXCHANGE, json={}, headers={"Origin": "https://evil.test"}).status_code == 403
    assert client.post(EXCHANGE, json={"git_remote": REMOTE, "code": "a" * 8192}).status_code == 413


def test_connector_lifecycle_and_scope(schema_dsn):
    migrate_postgres(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    desktop = TestClient(build_management(schema_dsn, ADMIN, ORIGIN), base_url=ORIGIN)
    registry = ProjectRegistry(schema_dsn)
    project = _register(admin, "alpha")
    other = _register(admin, "beta")
    base = f"/api/admin/projects/{project['id']}"
    url = base + "/connectors"
    pair = {"action": "pair", "name": "Desk", "workflow_id": project["workflow_id"]}
    assert desktop.get(url).status_code == 401
    assert viewer.get(url).status_code == viewer.post(url, json=pair).status_code == 403
    assert admin.post(url, json={**pair, "role": "reviewer"}).status_code == 400
    assert admin.post(url, json={**pair, "workflow_id": other["workflow_id"]}).status_code == 409
    code = admin.post(url, json=pair).json()["code"]
    sibling = uuid4()
    with psycopg.connect(schema_dsn) as db:
        db.execute("INSERT INTO project_workflows(project_id,id) VALUES (%s,%s)", (project["id"], sibling))
        assert db.execute("SELECT digest FROM project_connector_codes").fetchone()[0] == credential_digest(code)
    assert desktop.post(EXCHANGE, json={"git_remote": REMOTE, "code": code, "role": "reviewer"}).status_code == 400
    response = desktop.post(EXCHANGE, json={"git_remote": "https://EXAMPLE.test:443/repo/", "code": code})
    assert response.headers["cache-control"] == "no-store"
    linked = response.json()
    assert linked["mcp_url"] == ORIGIN + "/mcp"
    assert linked["project_id"] == project["id"] and linked["git_remote"] == REMOTE
    assert linked["workflow_id"] == project["workflow_id"]
    assert desktop.post(EXCHANGE, json={"git_remote": REMOTE, "code": code}).status_code == 401
    token = linked["token"]
    assert registry.resolve_agent_workflow(token, project["workflow_id"])
    assert registry.resolve_agent_workflow(token, sibling) is None
    assert registry.resolve_agent_workflow(token, other["workflow_id"]) is None
    assert admin.get(base + "/credentials").json() == []
    with psycopg.connect(schema_dsn) as db:
        assert not lock_credential_digest(db, project["id"], linked["id"], "agent")
    assert admin.get(url).json()[0]["id"] == linked["id"]
    rotate = {"action": "rotate", "id": linked["id"]}
    assert admin.post(url.replace(project["id"], other["id"]), json=rotate).status_code == 409
    replacement = admin.post(url, json=rotate).json()["code"]
    wrong = {"git_remote": "https://example.test/Repo.git", "code": replacement}
    assert desktop.post(EXCHANGE, json=wrong).status_code == 401
    assert registry.authenticate(token.encode())
    renewed = desktop.post(EXCHANGE, json={"git_remote": REMOTE, "code": replacement}).json()
    assert renewed["name"] == linked["name"] and renewed["workflow_id"] == linked["workflow_id"]
    assert registry.authenticate(token.encode()) is None
    assert registry.authenticate(renewed["token"].encode()).role == "agent"
    pending = admin.post(url, json={"action": "rotate", "id": renewed["id"]}).json()["code"]
    assert admin.post(url, json={"action": "revoke", "id": renewed["id"]}).json() == {"revoked": True}
    assert registry.authenticate(renewed["token"].encode()) is None
    assert desktop.post(EXCHANGE, json={"git_remote": REMOTE, "code": pending}).status_code == 401
    assert all(device["revoked"] for device in admin.get(url).json())
    audit = admin.get("/api/admin/audit").text
    for action in ("connector_pair", "connector_linked", "connector_rotated", "connector_revoke"):
        assert action in audit
    for secret in (code, token, replacement, renewed["token"], pending):
        assert secret not in audit and secret not in admin.get(url).text


def test_connector_expiry_stop_and_parallel_replay(schema_dsn):
    migrate_postgres(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    project = _register(admin, "alpha")
    base = f"/api/admin/projects/{project['id']}"
    stop = base + f"/workflows/{project['workflow_id']}/stop"
    pair = {"action": "pair", "name": "Desk", "workflow_id": project["workflow_id"]}
    url = base + "/connectors"
    expired = admin.post(url, json=pair).json()["code"]
    with psycopg.connect(schema_dsn) as db:
        db.execute("UPDATE project_connector_codes SET expires_at=clock_timestamp()")
    assert admin.post(EXCHANGE, json={"git_remote": REMOTE, "code": expired}).status_code == 401
    code = admin.post(url, json=pair).json()["code"]
    assert admin.post(stop, json={"active": True}).status_code == 200
    assert admin.post(url, json=pair).status_code == 409
    assert admin.post(EXCHANGE, json={"git_remote": REMOTE, "code": code}).status_code == 401
    assert admin.post(stop, json={"active": False}).status_code == 200
    assert admin.post(EXCHANGE, json={"git_remote": REMOTE, "code": code}).status_code == 401

    def exchange(value):
        client = TestClient(build_management(schema_dsn, ADMIN, ORIGIN), base_url=ORIGIN)
        return client.post(EXCHANGE, json={"git_remote": REMOTE, "code": value}).status_code

    fresh = admin.post(url, json=pair).json()["code"]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(exchange, [fresh, fresh])) == [200, 401]
    assert len(admin.get(url).json()) == 1
