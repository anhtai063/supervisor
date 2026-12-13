import json
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
from modules.project.domain.registration import ProjectRegistration
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.bootstrap.interface.server import Config
from tests.conftest import start_server
from tests.gitrepo import Sandbox, git


@dataclass(frozen=True)
class ManagedTarget:
    base: str
    port: int
    project: UUID
    workflow: UUID
    agent: str
    reviewer: str
    registry: ProjectRegistry
    profile: Path
    repo: Sandbox


@contextmanager
def managed_server(schema_dsn, repo, *, host="127.0.0.1", **profile_overrides):
    project, workflow = uuid4(), uuid4()
    registry = ProjectRegistry(schema_dsn)
    migrate_postgres(schema_dsn)
    registry.register(ProjectRegistration(
        project, f"fixture-{project}", "Fixture", "", git(repo.repo, "remote", "get-url", "origin"), "main",
    ), workflow)
    agent = registry.issue_agent_token(project)
    reviewer = registry.issue_reviewer_token(project)
    profile = Path(repo.root) / f"{workflow}.json"
    settings = repo.config()
    profile.write_text(json.dumps([{
        "project_id": str(project), "workflow_id": str(workflow), "repo_path": repo.repo,
        "build_cmd": settings.build_cmd, "test_cmd": settings.test_cmd,
        "test_timeout_sec": settings.test_timeout_sec, "isolation": {"export_tree": True},
        **profile_overrides,
    }]), encoding="utf-8")
    router = build_managed_router(schema_dsn, str(profile))
    with start_server(Config(host=host, port=0), managed_router=router) as (base, port):
        yield ManagedTarget(base, port, project, workflow, agent, reviewer, registry, profile, repo)


@asynccontextmanager
async def mcp_session(base_url: str, *, token: str):
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"}, timeout=30
    ) as http:
        async with streamable_http_client(base_url + "/mcp", http_client=http) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                yield s
