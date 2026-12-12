"""Real HTTP MCP and Git with a separate Reviewer Worker process."""
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from modules.legacy.config import Config
from modules.verification.infrastructure.isolated_executor import network_isolation_available, scoping_available
from tests.conftest import start_server
from tests.gitrepo import Sandbox, command, git
from tests.support.mcp import mcp_session


@pytest.mark.parametrize("stop_during, strict_isolation", [
    pytest.param(None, False, id="normal"),
    pytest.param("verification", False, id="stop-verifier"),
    pytest.param("review", False, id="stop-reviewer"),
    pytest.param(None, True, id="isolated-advisory"),
    pytest.param(None, "real", id="release-repositories"),
])
async def test_two_workflows_share_runtime_and_reviewer_process(tmp_path, monkeypatch, stop_during, strict_isolation):
    real = strict_isolation == "real"
    checkout_paths = [os.getenv(key) for key in (
        "TEST_MP70_SUPERVISOR_REPO", "TEST_MP70_COMPANION_REPO",
    )]
    if real and not all(checkout_paths):
        pytest.skip("MP-70 requires both pinned repository checkouts")
    if strict_isolation and not (scoping_available() and network_isolation_available()):
        pytest.skip("Linux mount and network namespaces are required")
    dsn = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")

    import psycopg

    from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    from modules.project.infrastructure.project_registry import ProjectRegistration, ProjectRegistry

    src = Path(__file__).resolve().parents[1] / "src"
    registry = ProjectRegistry(dsn)
    registry.migrate()
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(src / "backend"), str(src)))}
    env.pop("TEST_PROJECT_REGISTRY_POSTGRES_DSN", None)
    monkeypatch.setenv("MP12_FIRST_ENV", "first")
    monkeypatch.setenv("MP12_SECOND_ENV", "second")
    started = tmp_path / "stage-started"
    release = tmp_path / "stage-release"
    bindings, inputs, profiles = [], [], []
    readmes = {}
    for index, label in enumerate(("first", "second")):
        project, workflow = uuid4(), uuid4()
        sandbox = Sandbox(tmp_path / label)
        allowed = f"MP12_{label.upper()}_ENV"
        foreign = "MP12_SECOND_ENV" if label == "first" else "MP12_FIRST_ENV"
        verify_script = (
            "import os\nfrom pathlib import Path\n"
            f"assert Path('identity').read_text() == {label!r}\n"
            f"assert os.environ[{allowed!r}] == {label!r}\n"
            f"assert {foreign!r} not in os.environ\n"
        )
        isolation = {"env_allow": [allowed]}
        if strict_isolation:
            isolation.update(scope_filesystem=True, require_namespaces=True, export_tree=True, network="none")
            other_label = "second" if label == "first" else "first"
            verify_script += (
                "assert not Path('.git').exists()\n"
                f"assert not Path({str(tmp_path / other_label)!r}).exists()\n"
                "assert Path('/proc/net/route').read_text().splitlines()[1:] == []\n"
            )
        build_script = verify_script
        if label == "first" and stop_during == "verification":
            build_script += (
                f"import time\nPath({str(started)!r}).touch()\n"
                f"while not Path({str(release)!r}).exists():\n    time.sleep(0.05)\n"
            )
        if real:
            git(sandbox.dev, "fetch", checkout_paths[index], "HEAD")
            git(sandbox.dev, "reset", "--hard", "FETCH_HEAD")
            git(sandbox.dev, "push", "--force", "origin", "HEAD:main")
            baseline = git(sandbox.dev, "rev-parse", "HEAD")
            readme = (Path(sandbox.dev) / "README.md").read_bytes()
            digest = hashlib.sha256(readme).hexdigest()
            readmes[label] = digest
            verify_script += (
                "from hashlib import sha256\n"
                f"assert sha256(Path('README.md').read_bytes()).hexdigest() == {digest!r}\n"
            )
            build_script = verify_script
        else:
            baseline = sandbox.commit({}, "approved baseline")
        manifest = f"# Task Manifest\nRevision: 1\nBaseline: {baseline}\n- [required] TASK-1@1: Verify identity\n"
        manifest_file = tmp_path / f"{label}-manifest.md"
        manifest_file.write_text(manifest, encoding="utf-8")
        files = {
            "TASK_MANIFEST.md": manifest, "TASK_COMPLETIONS.md": "# Task Completions\n- TASK-1@1\n",
            "identity": label, f"build_{label}.py": build_script, f"test_{label}.py": verify_script,
        }
        if real:
            files["TASKS.md"] = "# Tasks\n- [ ] Review the release acceptance result\n"
        sha = sandbox.commit(files, label)
        assert not real or git(sandbox.dev, "rev-parse", "HEAD^") == baseline
        test_args = (sys.executable, f"test_{label}.py")
        if real:
            if index == 0:
                test_args = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                             "src/tests/test_rules.py")
            else:
                test_args = (sys.executable, "-m", "unittest", "discover", "-s", "tooling/content_import")
        registry.register(ProjectRegistration(project, f"project-{label}-{project}", label, "", sandbox.origin, "main"),
                          workflow)
        profiles.append({"project_id": str(project), "workflow_id": str(workflow),
                         "repo_path": sandbox.repo, "build_cmd": command(sys.executable, f"build_{label}.py"),
                         "test_cmd": command(*test_args),
                         "test_timeout_sec": 20, "budget_limit": 1, "review_timeout": 30,
                         "isolation": isolation,
                         "manifest_path": str(manifest_file)})
        key = f"SUPERVISOR_REVIEWER_TOKEN_{label.upper()}"
        env[key] = registry.issue_reviewer_token(project)
        bindings.append({
            "project_id": str(project), "workflow_id": str(workflow), "token_env": key,
            "repo_path": sandbox.repo, "model": label, "schema": str(src / "mcp_tool" / "reviewer" / "reviewer_schema.json"),
            "instructions": str(src / "mcp_tool" / "reviewer" / "REVIEWER_INSTRUCTIONS.md"),
        })
        inputs.append((registry.issue_agent_token(project), {
            "request_id": "same-report", "workflow_id": str(workflow), "commit": sha, "summary": label, "task_id": "TASK-1", "manifest_revision": 1,
        }))
    config_file = tmp_path / "bindings.json"
    config_file.write_text(json.dumps(bindings), encoding="utf-8")
    entry = tmp_path / "worker_fixture.py"
    review_gate = ""
    if stop_during == "review":
        review_gate = (
            "    if model == 'first':\n"
            f"        Path({str(started)!r}).touch()\n"
            f"        while not Path({str(release)!r}).exists():\n            await asyncio.sleep(0.05)\n"
        )
    if real:
        review_gate = (
            "    from hashlib import sha256\n"
            f"    expected = {readmes!r}\n"
            "    assert sha256((snapshot_dir / 'README.md').read_bytes()).hexdigest() == expected[model]\n"
            "    seen.add(model)\n"
            "    async with asyncio.timeout(12):\n"
            "        while len(seen) < 2:\n"
            "            await asyncio.sleep(0.05)\n"
        )
    entry.write_text(
        "import asyncio\nfrom pathlib import Path\n"
        "from mcp_tool.reviewer import reviewer_worker as worker\n"
        "seen = set()\n"
        "async def inference(*, snapshot_dir, model, **kwargs):\n"
        "    assert (snapshot_dir / 'identity').read_text() == model\n"
        f"{review_gate}"
        "    return {'action': 'technical_review', 'reason': model}\n"
        "worker.run_codex_inference = inference\n"
        "raise SystemExit(worker.main())\n", encoding="utf-8",
    )
    profile_file = tmp_path / "profiles.json"
    profile_file.write_text(json.dumps(profiles), encoding="utf-8")
    router = build_managed_router(dsn, str(profile_file))
    config = Config(token="isolated-legacy", host="127.0.0.1", port=0, data_dir=str(tmp_path / "legacy"))
    if real:
        legacy_repo = Sandbox(tmp_path / "legacy-continuity")
        legacy_sha = legacy_repo.commit({}, "legacy MCP report")
        config = legacy_repo.config(token=config.token, host=config.host, port=config.port)
    with start_server(config, managed_router=router) as (base, _):
        if real:
            async with mcp_session(base, token=config.token) as legacy:
                legacy_report = await legacy.call_tool("report_and_wait", {
                    "summary": "Check existing R7 workflow", "commit": legacy_sha,
                })
                assert not legacy_report.isError, legacy_report.content
                assert json.loads(legacy_report.content[0].text)["verdict"] == "continue"
            assert legacy_repo.history()[0]["verdict"] == "continue"
            async with mcp_session(base + "/v2", token=env[bindings[0]["token_env"]]) as reviewer:
                denied = await reviewer.call_tool("list_pending_decisions", {
                    "workflow_id": profiles[1]["workflow_id"],
                })
                assert denied.isError
        async def report(token, payload):
            async with mcp_session(base + "/v2", token=token) as client:
                result = await client.call_tool("report_and_wait", payload)
                assert not result.isError, result.content
                return json.loads(result.content[0].text)

        async with asyncio.timeout(45):
            completed = asyncio.gather(*(report(*entry) for entry in inputs))
            proc = None
            try:
                if strict_isolation:
                    async with mcp_session(base + "/v2", token=env[bindings[0]["token_env"]]) as reviewer:
                        scope = {"workflow_id": profiles[0]["workflow_id"]}
                        async with asyncio.timeout(15):
                            while True:
                                listed = await reviewer.call_tool("list_pending_decisions", scope)
                                assert not listed.isError
                                pending = json.loads(listed.content[0].text)
                                if pending:
                                    break
                                await asyncio.sleep(0.05)
                        decision = pending[0]
                        denied = await reviewer.call_tool("submit_review", {
                            **scope, "decision_id": decision["decision_id"],
                            "context_digest": decision["context_digest"],
                            "submission_id": "attempted-done", "action": "done",
                        })
                        assert denied.isError
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, str(entry), "--mcp-url", base + "/v2/mcp",
                    "--bindings", str(config_file), "--poll-interval", "0.15", env=env,
                )
                if stop_during:
                    async with asyncio.timeout(18):
                        while not started.exists():
                            await asyncio.sleep(0.05)
                    first_project, first_workflow = (
                        UUID(profiles[0][key]) for key in ("project_id", "workflow_id")
                    )
                    store = ManagedReportStorage(dsn)
                    try:
                        assert await asyncio.to_thread(store.set_stop, first_project, first_workflow, True)
                    finally:
                        release.touch()
                answers = await completed
                assert answers[1]["verdict"] == "continue"
                assert "Review the architecture" in answers[1]["next_instruction"]
                if stop_during:
                    assert answers[0]["verdict"] == "blocked"
                    assert "STOP" in answers[0]["assessment"]
                    assert await asyncio.to_thread(store.set_stop, first_project, first_workflow, False)
                else:
                    assert answers[0]["verdict"] == "continue"
                    assert "Review the architecture" in answers[0]["next_instruction"]
                assert await asyncio.gather(*(report(*entry) for entry in inputs)) == answers
                async with mcp_session(base + "/v2", token=inputs[0][0]) as agent:
                    denied = await agent.call_tool("get_report_status", {
                        "workflow_id": inputs[1][1]["workflow_id"], "request_id": "same-report",
                    })
                    assert denied.isError
            finally:
                if not completed.done():
                    completed.cancel()
                    await asyncio.gather(completed, return_exceptions=True)
                if proc is not None:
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
            used = db.execute("SELECT coalesce(sum(used), 0) FROM project_budget_days WHERE project_id = %s",
                              (project,)).fetchone()[0]
            if stop_during and profile == profiles[0]:
                assert evidence is None and decision is None
                assert used == (1 if stop_during == "review" else 0)
                continue
            assert evidence["task_id"] == "TASK-1" and evidence["commit_oid"] == payload["commit"]
            assert used == 1
            assert (facts["resolved_commit"], facts["verifier_status"]) == (payload["commit"], "pass")
            assert decision["action"] == "technical_review"
