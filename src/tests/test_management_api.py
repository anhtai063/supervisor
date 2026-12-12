"""Management API roles, credentials and migration 010 against a disposable PostgreSQL database.

Each test runs in its own schema, so it never touches other data in the database.
"""
import os
from uuid import UUID, uuid4

import pytest

ADMIN = "a" * 40
VIEWER = "v" * 40
ORIGIN = "https://admin.example.test"
REMOTE = "https://example.test/repo.git"


def _base_dsn():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")
    return dsn


@pytest.fixture
def schema_dsn():
    base = _base_dsn()
    import psycopg
    from psycopg.conninfo import make_conninfo
    name = f"mgmt_{uuid4().hex[:12]}"
    with psycopg.connect(base, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {name}")
    try:
        yield make_conninfo(
            base,
            options=f"-c search_path={name}",
        )
    finally:
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f"DROP SCHEMA {name} CASCADE")


def _client(dsn, host="203.0.113.1"):
    from starlette.testclient import TestClient

    from management import build_management

    return TestClient(build_management(dsn, ADMIN, ORIGIN, viewer_secret=VIEWER), base_url=ORIGIN,
                      client=(host, 50000), headers={"Origin": ORIGIN})


def _login(dsn, secret, host="203.0.113.1"):
    client = _client(dsn, host)
    assert client.post("/api/admin/login", json={"secret": secret}).status_code == 200
    return client


def _register(admin, key):
    response = admin.post("/api/admin/projects", json={"key": key, "name": key.title(), "git_remote": REMOTE, "git_branch": "main"})
    assert response.status_code == 201
    return response.json()


def test_migration_010_invalidates_old_sessions_and_adds_columns(schema_dsn):
    import psycopg
    from pathlib import Path

    from project_registry import ProjectRegistry

    folder = Path(__file__).resolve().parents[1] / "postgres_migrations"
    registry = ProjectRegistry(schema_dsn)
    # Build the schema as it was before migration 010, with a session issued under the old model.
    with psycopg.connect(schema_dsn) as db:
        db.execute("CREATE TABLE supervisor_schema_migrations (version integer PRIMARY KEY)")
        for path in sorted(folder.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version < 10:
                db.execute(path.read_text(encoding="utf-8"))
                db.execute("INSERT INTO supervisor_schema_migrations VALUES (%s)", (version,))
        db.execute("INSERT INTO management_sessions(digest,expires_at) VALUES (%s, now()+interval '1 hour')", (b"x" * 32,))
    registry.migrate()
    registry.migrate()  # repeating is safe
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT count(*) FROM management_sessions").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("INSERT INTO management_sessions(digest,expires_at,role) VALUES (%s, now(), 'root')", (b"y" * 32,))
        db.rollback()
        columns = {r[0] for r in db.execute("SELECT column_name::text FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='project_tokens'")}
        assert {"credential_id", "issued_at", "role"} <= columns


def test_viewer_is_read_only_and_cannot_reach_credentials(schema_dsn):
    from project_registry import ProjectRegistry

    ProjectRegistry(schema_dsn).migrate()
    admin = _login(schema_dsn, ADMIN)
    project = _register(admin, "alpha")["id"]
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    assert viewer.get("/api/admin/session").json() == {"role": "viewer"}
    assert viewer.get("/api/admin/projects").status_code == 200
    assert viewer.get("/api/admin/audit").status_code == 200
    assert viewer.get(f"/api/admin/projects/{project}/workflows").status_code == 200
    assert viewer.get(f"/api/admin/projects/{project}/jobs").status_code == 200
    # Everything that reads secrets or mutates state is forbidden.
    assert viewer.get(f"/api/admin/projects/{project}/credentials").status_code == 403
    assert viewer.post(f"/api/admin/projects/{project}/credentials", json={"action": "issue", "role": "agent"}).status_code == 403
    assert viewer.post("/api/admin/projects", json={"key": "beta", "name": "Beta", "git_remote": REMOTE, "git_branch": "main"}).status_code == 403
    assert viewer.post(f"/api/admin/projects/{project}/jobs", json={"step": 2}).status_code == 403
    workflow = admin.get(f"/api/admin/projects/{project}/workflows").json()[0]["id"]
    assert viewer.post(f"/api/admin/projects/{project}/workflows/{workflow}/stop", json={"active": True}).status_code == 403
    assert admin.get(f"/api/admin/projects/{project}/workflows").json()[0]["stop_active"] is False
    # Viewer may sign out, and the old cookie is then useless.
    assert viewer.post("/api/admin/logout", json={}).status_code == 200
    assert viewer.get("/api/admin/projects").status_code == 401


def test_unauthenticated_and_cross_origin_requests_are_rejected(schema_dsn):
    from project_registry import ProjectRegistry

    ProjectRegistry(schema_dsn).migrate()
    anonymous = _client(schema_dsn)
    for path in ("projects", "audit", "session", "accounts", "projects/missing/setup"):
        assert anonymous.get(f"/api/admin/{path}").status_code == 401
    admin = _login(schema_dsn, ADMIN)
    forged = admin.post("/api/admin/projects", json={"key": "gamma", "name": "G", "git_remote": REMOTE, "git_branch": "main"},
                        headers={"Origin": "https://evil.example.test"})
    assert forged.status_code == 403
    wrong_type = admin.post("/api/admin/projects", content=b"{}", headers={"Content-Type": "text/plain"})
    assert wrong_type.status_code == 403
    assert admin.get("/api/admin/projects").json() == []


def test_expired_session_is_rejected(schema_dsn):
    import psycopg

    from project_registry import ProjectRegistry

    ProjectRegistry(schema_dsn).migrate()
    admin = _login(schema_dsn, ADMIN)
    assert admin.get("/api/admin/session").status_code == 200
    with psycopg.connect(schema_dsn) as db:
        db.execute("UPDATE management_sessions SET expires_at = now() - interval '1 second'")
    assert admin.get("/api/admin/session").status_code == 401


def test_credentials_issue_list_revoke_and_project_isolation(schema_dsn):
    import psycopg

    from project_registry import ProjectRegistry

    registry = ProjectRegistry(schema_dsn)
    registry.migrate()
    admin = _login(schema_dsn, ADMIN)
    first, second = _register(admin, "first")["id"], _register(admin, "second")["id"]

    issued = admin.post(f"/api/admin/projects/{first}/credentials", json={"action": "issue", "role": "agent"})
    assert issued.status_code == 200 and issued.headers["Cache-Control"] == "no-store"
    token, credential = issued.json()["token"], issued.json()["id"]
    reviewer = admin.post(f"/api/admin/projects/{first}/credentials", json={"action": "issue", "role": "reviewer"}).json()

    principal = registry.authenticate(token.encode())
    assert principal is not None and principal.role == "agent" and str(principal.project_id) == first
    assert registry.authenticate(reviewer["token"].encode()).role == "reviewer"

    # Listing shows metadata only; the secret and its digest never come back.
    listing = admin.get(f"/api/admin/projects/{first}/credentials")
    assert {item["id"] for item in listing.json()} == {credential, reviewer["id"]}
    assert token not in listing.text and reviewer["token"] not in listing.text
    assert all(set(item) == {"id", "role", "issued_at", "revoked"} for item in listing.json())
    assert admin.get(f"/api/admin/projects/{second}/credentials").json() == []

    # A credential id from another project cannot be revoked through this project.
    assert admin.post(f"/api/admin/projects/{second}/credentials", json={"action": "revoke", "id": credential}).status_code == 404
    assert registry.authenticate(token.encode()) is not None

    assert admin.post(f"/api/admin/projects/{first}/credentials", json={"action": "revoke", "id": credential}).json() == {"revoked": True}
    assert registry.authenticate(token.encode()) is None
    assert registry.authenticate(reviewer["token"].encode()) is not None  # others unaffected
    assert admin.post(f"/api/admin/projects/{first}/credentials", json={"action": "revoke", "id": credential}).status_code == 404
    assert [i["revoked"] for i in admin.get(f"/api/admin/projects/{first}/credentials").json() if i["id"] == credential] == [True]

    for body in ({"action": "issue", "role": "admin"}, {"action": "issue"}, {"action": "drop"}, {"action": "revoke", "id": "not-a-uuid"}, []):
        assert admin.post(f"/api/admin/projects/{first}/credentials", json=body).status_code == 400
    assert admin.get("/api/admin/projects/not-a-uuid/credentials").status_code == 400
    assert admin.get(f"/api/admin/projects/{uuid4()}/credentials").status_code == 404

    with psycopg.connect(schema_dsn) as db:
        actions = [r[0] for r in db.execute("SELECT action FROM management_audit WHERE project_id=%s ORDER BY id", (first,))]
        stored = db.execute("SELECT count(*) FROM project_tokens WHERE project_id=%s AND digest=%s", (first, token.encode())).fetchone()[0]
    assert actions.count("credential_issue") == 2 and actions.count("credential_revoke") == 1
    assert stored == 0  # only a digest is persisted, never the token text



def test_release_branches_are_project_scoped_and_audited(schema_dsn):
    from project_registry import ProjectRegistry, ReviewBranch

    registry = ProjectRegistry(schema_dsn)
    registry.migrate()
    admin = _login(schema_dsn, ADMIN)
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    first = _register(admin, "first")["id"]
    second = _register(admin, "second")["id"]
    path = f"/api/admin/projects/{first}/release-branches"

    assert _client(schema_dsn).get(path).status_code == 401
    assert admin.get(path).json() is None
    assert admin.get(f"/api/admin/projects/{uuid4()}/release-branches").status_code == 404

    branches = {"review_branch": "release/review", "main_branch": "trunk"}
    assert viewer.post(path, json=branches).status_code == 403
    assert admin.post(path, json=branches, headers={"Origin": "https://other.test"}).status_code == 403
    for invalid in (
        {"review_branch": "trunk", "main_branch": "trunk"},
        {"review_branch": "HEAD", "main_branch": "trunk"},
        {"review_branch": "release/.hidden", "main_branch": "trunk"},
        {"review_branch": "release/review", "main_branch": None},
    ):
        assert admin.post(path, json=invalid).status_code == 400

    assert admin.post(path, json=branches).json() == branches
    assert admin.post(path, json=branches).json() == branches
    assert viewer.get(path).json() == branches
    assert registry.get_review_branch(UUID(first)) == ReviewBranch("release/review", 1)
    assert viewer.get(f"/api/admin/projects/{second}/release-branches").json() is None
    assert registry.get_review_branch(UUID(second)) is None
    assert all(project["git_branch"] == "main" for project in viewer.get("/api/admin/projects").json())

    changed = {**branches, "main_branch": "main"}
    assert admin.post(path, json=changed).json() == changed
    assert viewer.get(path).json() == changed
    assert registry.get_review_branch(UUID(first)) == ReviewBranch("release/review", 1)
    audit = [entry for entry in admin.get("/api/admin/audit").json()
             if entry["action"] == "release_branches"]
    assert len(audit) == 2
    assert all(entry["project_id"] == first for entry in audit)

def test_migration_021_preserves_configured_branches(schema_dsn, tmp_path, monkeypatch):
    import psycopg
    from pathlib import Path

    import project_registry

    migrations = tmp_path / "postgres_migrations"
    migrations.mkdir()
    folder = Path(project_registry.__file__).with_name("postgres_migrations")
    for migration in folder.glob("*.sql"):
        if int(migration.name.split("_", 1)[0]) <= 20:
            (migrations / migration.name).write_bytes(migration.read_bytes())
    registry = project_registry.ProjectRegistry(schema_dsn)
    with monkeypatch.context() as patch:
        patch.setattr(project_registry, "__file__", str(tmp_path / "project_registry.py"))
        registry.migrate()
    project, workflow = uuid4(), uuid4()
    registry.register(project_registry.ProjectRegistration(project, "release", "Release", "", REMOTE, "main"),
                      workflow)
    with psycopg.connect(schema_dsn) as db:
        db.execute(
            "INSERT INTO project_release_branches (project_id, review_branch, main_branch) VALUES (%s, %s, %s)",
            (project, "release/review", "trunk"),
        )
    registry.migrate()
    registry.migrate()
    assert registry.get_review_branch(project) == project_registry.ReviewBranch("release/review", 1)
    admin = _login(schema_dsn, ADMIN)
    assert admin.get(f"/api/admin/projects/{project}/release-branches").json() == {
        "review_branch": "release/review", "main_branch": "trunk",
    }
    with psycopg.connect(schema_dsn) as db:
        for target in ("release/other", "release/review"):
            db.execute("UPDATE project_release_branches SET review_branch=%s WHERE project_id=%s", (target, project))
    assert registry.get_review_branch(project) == project_registry.ReviewBranch("release/review", 3)


def test_review_lookup_rejects_portal_branch_aba(schema_dsn):
    import asyncio
    from types import SimpleNamespace

    from project_registry import ProjectRegistration, ProjectRegistry, ReviewBranch
    from project_routing import ProjectRouter

    registry = ProjectRegistry(schema_dsn)
    registry.migrate()
    project, workflow, outsider = uuid4(), uuid4(), uuid4()
    registry.register(ProjectRegistration(project, "release", "Release", "", REMOTE, "main"), workflow)
    registry.register(ProjectRegistration(outsider, "outsider", "Outsider", "", REMOTE, "main"), uuid4())
    admin = _login(schema_dsn, ADMIN)
    path = f"/api/admin/projects/{project}/release-branches"
    configured = {"review_branch": "release/review", "main_branch": "main"}
    other = {**configured, "review_branch": "release/other"}
    reviewer = registry.authenticate(registry.issue_reviewer_token(project).encode())
    outside_reviewer = registry.authenticate(registry.issue_reviewer_token(outsider).encode())
    evidence = {"branch": "feature/TASK-1", "commit": "a" * 40}

    def read(context, number, proof, *, review_branch):
        assert number == 1 and proof == evidence
        assert context.project.git_branch == "main"
        assert review_branch == ReviewBranch(configured["review_branch"], 1)
        assert admin.post(path, json=other).json() == other
        assert admin.post(path, json=configured).json() == configured
        return {"status": "approved"}

    router = ProjectRouter(registry, None, preflight=SimpleNamespace(review_evidence=lambda *_: evidence),
                           github_reviews={workflow: SimpleNamespace(read=read)})
    assert admin.post(path, json=configured).json() == configured
    with pytest.raises(ValueError, match="workflow is unavailable"):
        asyncio.run(router.get_github_review_context(outside_reviewer, workflow, 1, "proof", "TASK-1", 1))
    with pytest.raises(ValueError, match="review branch changed during GitHub review lookup"):
        asyncio.run(router.get_github_review_context(reviewer, workflow, 1, "proof", "TASK-1", 1))
    assert registry.get_review_branch(project) == ReviewBranch(configured["review_branch"], 3)


def test_reviewer_provider_saves_both_models_and_keeps_key_write_only(schema_dsn, monkeypatch):
    from starlette.testclient import TestClient
    import psycopg

    from credential_vault import Keyring
    from management import build_management
    from project_registry import ProjectRegistry
    from reviewer_provider import ProviderError, configured_provider, load_row

    ProjectRegistry(schema_dsn).migrate()
    keys = Keyring({"test": b"a" * 32}, "test")
    tested = []

    def probe(provider, model):
        tested.append((provider.base_url, model, provider.headers))
        if model == "unavailable":
            raise ProviderError("Unavailable")

    monkeypatch.setattr("reviewer_provider.connection_test", probe)
    monkeypatch.delenv("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", raising=False)
    admin = TestClient(build_management(schema_dsn, ADMIN, ORIGIN, vault_keys=keys), base_url=ORIGIN,
                       headers={"Origin": ORIGIN})
    endpoint = "/api/admin/reviewer-provider"
    assert admin.get(endpoint).status_code == 401
    assert admin.post("/api/admin/login", json={"secret": ADMIN}).status_code == 200
    viewer = _login(schema_dsn, VIEWER, "203.0.113.2")
    data = {"base_url": "http://192.0.2.10:20128/v1", "strong_model": "large",
            "cheap_model": "small", "api_key": "test-provider-key"}
    assert viewer.get(endpoint).status_code == 403
    assert viewer.post(endpoint, json=data).status_code == 403
    assert admin.post(endpoint, json=data, headers={"Origin": "https://untrusted.test"}).status_code == 403
    failed = admin.post(endpoint, json={**data, "cheap_model": "unavailable"})
    assert failed.status_code == 400 and "cheap" in failed.json()["error"]
    assert admin.get(endpoint).json()["strong_model"] == ""
    tested.clear()

    saved = admin.post(endpoint, json=data)
    assert saved.status_code == 200
    assert saved.json() == admin.get(endpoint).json() == {
        "base_url": data["base_url"], "strong_model": "large", "cheap_model": "small",
        "has_api_key": True, "enabled": True,
    }
    expected_headers = {"Authorization": "Bearer test-provider-key"}
    assert tested == [(data["base_url"], model, expected_headers) for model in ("large", "small")]
    with psycopg.connect(schema_dsn) as db:
        row = load_row(db)
        assert data["api_key"].encode() not in bytes(row[4])
        provider = configured_provider(row, keys)
        assert provider.for_decision({"context": {"activation_probe": True}}) == "small"
        assert provider.for_decision({"context": {"activation_probe": "true"}}) == "large"
        assert provider.for_decision({"context": {"hard_rule": "next_task"}}) == "large"
    assert admin.post(endpoint, json={**data, "api_key": "", "cheap_model": "small-v2"}).status_code == 200
    assert tested[-1] == (data["base_url"], "small-v2", expected_headers)
    monkeypatch.setenv("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", "https://other.example.test")
    assert admin.post(endpoint, json={**data, "base_url": "https://untrusted.test/v1"}).status_code == 400
    assert admin.post(endpoint, json={**data, "base_url": "https://other.example.test/v1", "api_key": ""}).status_code == 200
    assert tested[-1] == ("https://other.example.test/v1", "small", {})
    assert admin.get(endpoint).json()["has_api_key"] is False
