"""Build and observe managed workflows in MP-12 scenarios."""
import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest

from tests.bootstrap.migrations import migrate_postgres
from testkit.gitrepo import Sandbox, command

DSN = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
PASS_SCRIPT = "print('ok')\n"


@pytest.fixture
def registry():
    from modules.project.testing.registry import ProjectRegistry
    reg = ProjectRegistry(DSN)
    migrate_postgres(DSN)
    return reg


@dataclass
class Flow:
    """One registered project/workflow with its own Git sandbox and approved manifest."""
    project: object
    workflow: object
    sandbox: Sandbox
    agent: str
    reviewer: str
    profile: dict
    manifest_file: Path
    registry: object
    shas: dict

    def commit(self, files, message="c"):
        return self.sandbox.commit(files, message)


def make_flow(tmp_path, label, registry, *, tasks=("TASK-1",), budget=1, test_script=PASS_SCRIPT,
              project=None, review_timeout=1, done=True):
    from modules.project.api.registration import ProjectRegistration

    project, workflow = project or uuid4(), uuid4()
    sandbox = Sandbox(tmp_path / label)
    baseline = sandbox.commit({}, "approved baseline")
    rows = "".join(f"- [required] {t}@1: criteria {t}\n" for t in tasks)
    manifest = f"# Task Manifest\nRevision: 1\nBaseline: {baseline}\n{rows}"
    manifest_file = tmp_path / f"{label}-manifest.md"
    manifest_file.write_text(manifest, encoding="utf-8")
    box = "x" if done else " "
    base = {
        "TASK_MANIFEST.md": manifest, "TASKS.md": "# Tasks\n" + "".join(f"- [{box}] {t}\n" for t in tasks),
        "t.py": test_script,
    }
    # A task commit must introduce exactly one completion marker: one commit per task.
    shas = {}
    for i, t in enumerate(tasks, start=1):
        marker = "# Task Completions\n" + "".join(f"- {x}@1\n" for x in tasks[:i])
        shas[t] = sandbox.commit({**base, "TASK_COMPLETIONS.md": marker}, f"complete {t}")
    registry.register(ProjectRegistration(project, f"p-{label}-{project}"[:60].lower(), label, "",
                                          sandbox.origin, "main"), workflow)
    profile = {"project_id": str(project), "workflow_id": str(workflow), "repo_path": sandbox.repo,
               "build_cmd": "", "test_cmd": command(sys.executable, "t.py"), "test_timeout_sec": 20,
               "budget_limit": budget, "review_timeout": review_timeout, "manifest_path": str(manifest_file)}
    return Flow(project, workflow, sandbox, registry.issue_agent_token(project),
                registry.issue_reviewer_token(project), profile, manifest_file, registry, shas)


def head(flow):
    from testkit.gitrepo import git
    return git(flow.sandbox.dev, "rev-parse", "HEAD")


def build_operations(flows, **kw):
    """ManagedWorkflowOperations built exactly as managed_runtime builds it."""
    from modules.workflow.testing.storage import ManagedReportStorage
    from tests.bootstrap.runtime import build_managed_router
    import json as _json
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        _json.dump([flow.profile for flow in flows], f)
    router = build_managed_router(DSN, f.name)
    os.unlink(f.name)
    return router


def agent_call(router, flow, request_id="r1", *, commit=None, summary="done", task="TASK-1", rev=1):
    from modules.access.api.identity import ManagedPrincipal  # noqa: F401  (principal is resolved by the router)

    principal = router.authenticate(flow.agent.encode())
    assert principal is not None
    return router.report_and_wait(principal, flow.workflow, request_id, summary,
                                  commit or flow.shas.get(task) or head(flow), "",
                                  task_id=task, manifest_revision=rev)


def used(project):
    import psycopg
    with psycopg.connect(DSN) as db:
        return db.execute("SELECT coalesce(sum(used), 0) FROM project_budget_days WHERE project_id = %s",
                          (project,)).fetchone()[0]


async def wait_until(predicate, timeout=15.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.02)


def kill_lock_session(operations):
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (operations._authority.info.backend_pid,))


def tempfile_dir():
    import tempfile
    return tempfile.gettempdir()
