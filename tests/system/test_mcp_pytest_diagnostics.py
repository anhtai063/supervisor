import json
import os
import shlex
import subprocess
import sys
from uuid import uuid4

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.bootstrap.interface.server import Config
from tests.test_management_api import schema_dsn
from tests.conftest import start_server
from tests.gitrepo import Sandbox, command
from tests.support.mcp import mcp_session


def test_pytest_diagnostics_copies_packaged_plugin(tmp_path):
    from modules.verification.infrastructure.pytest_diagnostics import prepare

    args = ["pytest"]
    report = prepare(args, {}, str(tmp_path))

    assert report is not None
    assert (report.parent / f"{args[2]}.py").is_file()


def managed_client(tmp_path, dsn, repo, test_cmd):
    from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
    from modules.project.domain.registration import ProjectRegistration
    from modules.project.infrastructure.project_registry import ProjectRegistry

    project, workflow = uuid4(), uuid4()
    registry = ProjectRegistry(dsn)
    migrate_postgres(dsn)
    registry.register(ProjectRegistration(
        project, f"pytest-report-{project}", "Pytest report", "", repo.origin, "main",
    ), workflow)
    token = registry.issue_agent_token(project)
    profile = tmp_path / "profiles.json"
    profile.write_text(json.dumps([{
        "project_id": str(project), "workflow_id": str(workflow), "repo_path": repo.repo,
        "test_cmd": test_cmd, "isolation": {"export_tree": True},
    }]), encoding="utf-8")
    router = build_managed_router(dsn, str(profile))
    return router, workflow, token


@pytest.mark.parametrize("scenario", ["cases", "collection", "usage"])
async def test_pytest_diagnostics_survive_mcp_status_and_replay(tmp_path, scenario, schema_dsn):
    repo = Sandbox(tmp_path)
    source = {
        "cases": """
import pytest

@pytest.fixture
def broken():
    raise RuntimeError("PRIVATE_TEST_OUTPUT")

def test_fixture(broken):
    pass

@pytest.mark.parametrize("value", range(2), ids=["demo value", "ghp_SECRET_PLACEHOLDER"])
def test_value(value):
    assert value < 0, "PRIVATE_TEST_OUTPUT"
""",
        "collection": 'raise RuntimeError("PRIVATE_TEST_OUTPUT")\n',
        "usage": "def test_pass(): pass\n",
    }[scenario]
    sha = repo.commit({"src/pytest.ini": "[pytest]\n", "src/tests/test_example.py": source})
    args = ["-c", "src/pytest.ini", "-q", "src/tests"]
    if scenario == "usage":
        args.append("--supervisor-unknown-option")
    router, workflow, token = managed_client(tmp_path, schema_dsn, repo, command(sys.executable, "-m", "pytest", *args))
    request = {"request_id": "pytest-diagnostic", "workflow_id": str(workflow)}
    payload = {**request, "summary": "verify", "commit": sha, "test_output": "UNTRUSTED_CLIENT_OUTPUT"}

    with start_server(Config(host="127.0.0.1", port=0), managed_router=router) as (base, _):
        async with mcp_session(base, token=token) as session:
            result = await session.call_tool("report_and_wait", payload)
            assert not result.isError
            report = json.loads(result.content[0].text)
        async with mcp_session(base, token=token) as session:
            status = await session.call_tool("get_report_status", request)
            replay = await session.call_tool("report_and_wait", payload)

    status = json.loads(status.content[0].text)
    assert status["result"]["verification"]["commit"] == sha
    assert status["result"] == report == json.loads(replay.content[0].text)
    for text in (result.content[0].text, json.dumps(status)):
        assert "PRIVATE_TEST_OUTPUT" not in text
        assert "UNTRUSTED_CLIENT_OUTPUT" not in text
        assert "ghp_SECRET_PLACEHOLDER" not in text
    details = report["verification"]
    assert details["commit"] == sha
    assert details["cwd"] == "."
    if scenario == "usage":
        assert details["state"] == "usage_error"
        assert not details["report_available"] and not details["failures"]
    elif scenario == "collection":
        assert details["state"] == "collection_failed"
        assert [(item["nodeid"], item["phase"]) for item in details["failures"]] == [
            ("tests/test_example.py", "collection"),
        ]
    else:
        assert details["state"] == "tests_failed"
        assert details["total_failures"] == 3
        assert [(item["nodeid"], item["phase"]) for item in details["failures"]] == [
            ("tests/test_example.py::test_fixture", "setup"),
            ("tests/test_example.py::test_value[demo value]", "call"),
        ]
        failure = details["failures"][1]
        argv = failure["rerun_argv"]
        assert argv[-1] == "src/tests/test_example.py::test_value[demo value]"
        rerun = subprocess.run([sys.executable, *argv[1:]], cwd=repo.dev, capture_output=True, text=True)
        assert rerun.returncode == 1 and "1 failed" in rerun.stdout and "test_fixture" not in rerun.stdout


async def test_managed_pytest_diagnostics_are_persisted(tmp_path):
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")

    repo = Sandbox(tmp_path)
    sha = repo.commit({"test_project.py": 'def test_project():\n    assert False, "PRIVATE_TEST_OUTPUT"\n'})
    router, workflow, token = managed_client(tmp_path, dsn, repo, command(sys.executable, "-m", "pytest", "-q"))
    with start_server(Config(host="127.0.0.1", port=0), managed_router=router) as (base, _):
        async with mcp_session(base, token=token) as session:
            request = {"request_id": "diagnostic", "workflow_id": str(workflow)}
            result = await session.call_tool("report_and_wait", {**request, "summary": "verify", "commit": sha})
            assert not result.isError
            status = await session.call_tool("get_report_status", request)

    report = json.loads(result.content[0].text)
    stored = json.loads(status.content[0].text)
    assert stored["result"] == report
    assert "PRIVATE_TEST_OUTPUT" not in result.content[0].text
    assert "PRIVATE_TEST_OUTPUT" not in status.content[0].text
    assert report["verification"]["commit"] == sha
    failure, = report["verification"]["failures"]
    assert failure["nodeid"] == "test_project.py::test_project"
    argv = failure["rerun_argv"]
    assert argv[0] == "python" and argv[-1] == failure["nodeid"]
    assert shlex.split(failure["rerun_command"]) == argv
    rerun = subprocess.run([sys.executable, *argv[1:]], cwd=repo.dev, capture_output=True, text=True)
    assert rerun.returncode == 1 and "1 failed" in rerun.stdout
