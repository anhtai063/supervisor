"""Real HTTP MCP and Git with a separate Reviewer Worker process."""
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from config import Config
from tests.conftest import start_server
from tests.gitrepo import Sandbox, command
from tests.test_ping import mcp_session


async def test_two_workflows_share_runtime_and_reviewer_process(tmp_path):
    dsn = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")

    import psycopg

    from managed_runtime import build_managed_router
    from project_registry import ProjectRegistration, ProjectRegistry

    src = Path(__file__).resolve().parents[1]
    registry = ProjectRegistry(dsn)
    registry.migrate()
    env = {**os.environ, "PYTHONPATH": str(src)}
    env.pop("TEST_PROJECT_REGISTRY_POSTGRES_DSN", None)
    bindings, inputs, profiles = [], [], []
    for label in ("first", "second"):
        project, workflow = uuid4(), uuid4()
        sandbox = Sandbox(tmp_path / label)
        verify_script = f"from pathlib import Path\nassert Path('identity').read_text() == {label!r}\n"
        baseline = sandbox.commit({}, "approved baseline")
        manifest = f"# Task Manifest\nRevision: 1\nBaseline: {baseline}\n- [required] TASK-1@1: Verify identity\n"
        manifest_file = tmp_path / f"{label}-manifest.md"
        manifest_file.write_text(manifest, encoding="utf-8")
        sha = sandbox.commit({
            "TASK_MANIFEST.md": manifest, "TASK_COMPLETIONS.md": "# Task Completions\n- TASK-1@1\n",
            "identity": label, f"build_{label}.py": verify_script, f"test_{label}.py": verify_script,
        }, label)
        registry.register(ProjectRegistration(project, f"project-{label}-{project}", label, "", sandbox.origin, "main"),
                          workflow)
        profiles.append({"project_id": str(project), "workflow_id": str(workflow),
                         "repo_path": sandbox.repo, "build_cmd": command(sys.executable, f"build_{label}.py"),
                         "test_cmd": command(sys.executable, f"test_{label}.py"),
                         "test_timeout_sec": 20, "budget_limit": 1, "review_timeout": 30,
                         "manifest_path": str(manifest_file)})
        key = f"SUPERVISOR_REVIEWER_TOKEN_{label.upper()}"
        env[key] = registry.issue_reviewer_token(project)
        bindings.append({
            "project_id": str(project), "workflow_id": str(workflow), "token_env": key,
            "repo_path": sandbox.repo, "model": label, "schema": str(src / "reviewer" / "reviewer_schema.json"),
            "instructions": str(src / "reviewer" / "REVIEWER_INSTRUCTIONS.md"),
        })
        inputs.append((registry.issue_agent_token(project), {
            "request_id": "same-report", "workflow_id": str(workflow), "commit": sha, "summary": label, "task_id": "TASK-1", "manifest_revision": 1,
        }))
    config_file = tmp_path / "bindings.json"
    config_file.write_text(json.dumps(bindings), encoding="utf-8")
    entry = tmp_path / "worker_fixture.py"
    entry.write_text(
        "from reviewer import reviewer_worker as worker\n"
        "async def inference(*, snapshot_dir, model, **kwargs):\n"
        "    assert (snapshot_dir / 'identity').read_text() == model\n"
        "    return {'action': 'technical_review', 'reason': model}\n"
        "worker.run_codex_inference = inference\n"
        "raise SystemExit(worker.main())\n", encoding="utf-8",
    )
    profile_file = tmp_path / "profiles.json"
    profile_file.write_text(json.dumps(profiles), encoding="utf-8")
    router = build_managed_router(dsn, str(profile_file))
    config = Config(token="isolated-legacy", host="127.0.0.1", port=0, data_dir=str(tmp_path / "legacy"))
    with start_server(config, managed_router=router) as (base, _):
        async def report(token, payload):
            async with mcp_session(base + "/v2", token=token) as client:
                result = await client.call_tool("report_and_wait", payload)
                assert not result.isError, result.content
                return json.loads(result.content[0].text)

        async with asyncio.timeout(45):
            completed = asyncio.gather(*(report(*entry) for entry in inputs))
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(entry), "--mcp-url", base + "/v2/mcp",
                "--bindings", str(config_file), "--poll-interval", "0.15", env=env,
            )
            try:
                answers = await completed
                assert all("Review the architecture" in answer["next_instruction"] for answer in answers)
                assert await asyncio.gather(*(report(*entry) for entry in inputs)) == answers
                async with mcp_session(base + "/v2", token=inputs[0][0]) as agent:
                    denied = await agent.call_tool("get_report_status", {
                        "workflow_id": inputs[1][1]["workflow_id"], "request_id": "same-report",
                    })
                    assert denied.isError
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()
    with psycopg.connect(dsn) as db:
        for (profile, (_, payload)) in zip(profiles, inputs, strict=True):
            project, workflow = profile["project_id"], profile["workflow_id"]
            rows = list(db.execute(
                "SELECT verification, review_submission, evidence, state FROM managed_report_requests "
                "WHERE (project_id, workflow_id) = (%s, %s)", (project, workflow),
            ))
            assert len(rows) == 1
            facts, decision, evidence, state = rows[0]
            assert state == "finalized"
            assert evidence["task_id"] == "TASK-1" and evidence["commit_oid"] == payload["commit"]
            assert db.execute("SELECT sum(used) FROM project_budget_days WHERE project_id = %s",
                              (project,)).fetchone()[0] == 1
            assert (facts["resolved_commit"], facts["verifier_status"]) == (payload["commit"], "pass")
            assert decision["action"] == "technical_review"
