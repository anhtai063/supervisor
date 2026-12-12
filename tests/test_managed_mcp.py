import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from uuid import uuid4

from starlette.testclient import TestClient

from modules.legacy.config import Config
from server import build_app
from tests.test_auth import INIT


def test_managed_mcp_routes_principals_without_opening_legacy_access(tmp_path):
    dsn = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")

    from modules.project.infrastructure.project_registry import ProjectRegistration, ProjectRegistry
    from modules.project.application.project_routing import ProjectRouter

    project_a, project_b, workflow_a, workflow_b = (uuid4() for _ in range(4))
    registry = ProjectRegistry(dsn)
    registry.migrate()
    for project, workflow in ((project_a, workflow_a), (project_b, workflow_b)):
        registry.register(ProjectRegistration(
            project, f"project-{project}", "Project", "", f"https://example.test/{project}", "main",
        ), workflow)
    agent_a = registry.issue_agent_token(project_a)
    agent_b = registry.issue_agent_token(project_b)
    reviewer_a = registry.issue_reviewer_token(project_a)
    reports = {}

    class TestOperations:
        async def report_and_wait(self, context, request_id, summary, *args, **kwargs):
            reports[context.project.id, context.workflow_id, request_id] = summary
            return summary

        async def get_report_status(self, context, request_id):
            return reports[context.project.id, context.workflow_id, request_id]

        async def list_pending_decisions(self, context):
            return str(context.project.id)

        async def submit_review(self, context, decision_id, submission_id, context_digest, action):
            return str(context.project.id)

    def post(client, token, payload, path="/v2/mcp"):
        return client.post(path, json=payload, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26",
        })

    def call(client, token, name, **arguments):
        response = post(client, token, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        assert response.status_code == 200, response.text
        if response.headers["content-type"].startswith("text/event-stream"):
            event = next(line.removeprefix("data: ") for line in response.text.splitlines()
                         if line.startswith("data: "))
            return json.loads(event)["result"]
        return response.json()["result"]

    app = build_app(Config(token="legacy", data_dir=str(tmp_path)), managed_router=ProjectRouter(registry, TestOperations()))
    with TestClient(app) as client:
        assert post(client, "invalid", INIT).status_code == 401
        assert post(client, agent_a, INIT, path="/mcp").status_code == 401
        init = post(client, agent_a, INIT)
        assert init.status_code == 200 and "mcp-session-id" not in init.headers
        report = {"request_id": "same", "summary": "first", "commit": "a" * 40}
        assert call(client, agent_a, "report_and_wait", **report)["isError"]
        assert call(client, "legacy", "report_and_wait", workflow_id=str(workflow_a), **report)["isError"]
        assert call(client, reviewer_a, "report_and_wait", workflow_id=str(workflow_a), **report)["isError"]
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(call, client, agent_a, "report_and_wait", workflow_id=str(workflow_a), **report)
            second = executor.submit(call, client, agent_b, "report_and_wait", workflow_id=str(workflow_b),
                                     **{**report, "summary": "second"})
            assert first.result()["content"][0]["text"] == "first"
            assert second.result()["content"][0]["text"] == "second"
        result = call(client, agent_a, "get_report_status", workflow_id=str(workflow_a), request_id="same")
        assert result["content"][0]["text"] == "first"
        assert call(client, agent_a, "get_report_status", workflow_id=str(workflow_b), request_id="same")["isError"]
        assert call(client, agent_a, "list_pending_decisions", workflow_id=str(workflow_a))["isError"]
        assert call(client, reviewer_a, "list_pending_decisions", workflow_id=str(workflow_b))["isError"]
        review = {"workflow_id": str(workflow_a), "decision_id": "one", "submission_id": "sub", "context_digest": "0" * 64}
        assert call(client, reviewer_a, "submit_review", action="done", **review)["isError"]
        assert call(client, reviewer_a, "submit_review", action="continue", **review)["content"][0]["text"] == str(project_a)
