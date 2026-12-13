"""Use a real MCP transport, Agent auth, management session and disposable PostgreSQL."""
import asyncio
import json
from types import SimpleNamespace
from uuid import UUID

import psycopg

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.bootstrap.interface.change_review import install_change_review
from modules.bootstrap.interface.project_router import ProjectRouter
from modules.bootstrap.interface.server import Config
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.verification.application.preflight import Preflight
from modules.verification.application.review_submission import ReviewSubmissions
from modules.verification.infrastructure.preflight_queue import PreflightQueue
from tests.conftest import start_server
from tests.support.mcp import mcp_session
from tests.test_management_api import ADMIN, ORIGIN, _login, _register


async def test_two_projects_mcp_settings_and_stop(schema_dsn, monkeypatch, tmp_path):
    migrate_postgres(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    registry = ProjectRegistry(schema_dsn)
    projects, providers = [], {}
    for name in ("first", "second"):
        row = _register(admin, name)
        project, workflow = UUID(row["id"]), UUID(row["workflow_id"])
        path = f"/api/admin/projects/{project}"
        response = admin.post(path + "/release-branches", json={"review_branch": "review", "main_branch": "main"})
        assert response.status_code == 200
        credential = admin.post(path + "/credentials", json={"role": "agent", "action": "issue"}).json()
        projects.append((project, workflow, path, credential))
        providers[workflow] = SimpleNamespace(allow_pr_submission=True, client_id="fixture")
    queue = PreflightQueue(schema_dsn)
    monkeypatch.setattr(queue, "connect", lambda: psycopg.connect(schema_dsn))

    def resolve(scope):
        policy = SimpleNamespace(export_tree=True, scope_filesystem=True, require_namespaces=True)
        task = SimpleNamespace(task_id="DOCS")
        return SimpleNamespace(verifier=SimpleNamespace(expected_remote=scope.project.git_remote, policy=policy),
                               manifest=SimpleNamespace(revision=4, tasks=[task]))

    preflight = Preflight(queue, registry, resolve, {w: "tasks/" for w in providers}, lambda: True,
                          database_error=psycopg.Error)
    submissions = ReviewSubmissions(registry, preflight, providers, database_errors=(psycopg.Error,))
    router = ProjectRouter(registry, SimpleNamespace(), preflight=preflight, github_reviews=providers,
                           review_submissions=submissions)
    secret = tmp_path / "fixture-secret"
    secret.write_text("fixture")
    install_change_review(admin.app, router, ORIGIN, enabled=True, secret_file=str(secret))
    assert admin.get("/api/admin/session").json()["change_review"] is True
    project, first, path, credential = projects[0]
    _, second, _, other = projects[1]
    inbox = {"action": "list", "project_id": str(project), "workflow_id": str(first)}
    assert admin.post("/api/admin/change-review", json=inbox).json() == []

    async def settings(client, workflow):
        return await client.call_tool("get_review_settings", {"workflow_id": str(workflow)})

    with start_server(Config(host="127.0.0.1", port=0), managed_router=router) as (url, _):
        async with mcp_session(url, token=credential["token"]) as a, mcp_session(url, token=other["token"]) as b:
            results = await asyncio.gather(settings(a, first), settings(b, second))
            for result in results:
                assert not result.isError
                data = json.loads(result.content[0].text)
                assert data["task_ids"] == ["DOCS"] and data["allowed_prefixes"] == ["tasks/"]
                assert not data["stop_active"] and not data["auto_merge"]
            assert (await settings(a, second)).isError
            async with mcp_session(url, token=registry.issue_reviewer_token(project)) as reviewer:
                assert (await settings(reviewer, first)).isError
            assert admin.post(path + f"/workflows/{first}/stop", json={"active": True}).status_code == 200
            assert json.loads((await settings(a, first)).content[0].text)["stop_active"]
            assert admin.post(path + "/credentials", json={"action": "revoke", "id": credential["id"]}).is_success
            assert not (await asyncio.wait_for(settings(b, second), timeout=8)).isError
            assert registry.authenticate(credential["token"].encode()) is None
