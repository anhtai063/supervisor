"""MP-12-01 acceptance: foreign access, replay, fencing, STOP, manifest, budget and legacy parity.

Real PostgreSQL and real Git. Every test registers its own random projects, so the
suite is safe on a shared disposable database.
"""
import asyncio
import json
import os
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

import pytest

from modules.legacy.config import Config
from modules.legacy.engine import Engine
from tests.conftest import start_server
from tests.gitrepo import Sandbox, command
from tests.support.mcp import mcp_session

DSN = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="A disposable PostgreSQL database is required")

SRC = Path(__file__).resolve().parents[1] / "src" / "backend"
PASS_SCRIPT = "print('ok')\n"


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
    from modules.project.infrastructure.project_registry import ProjectRegistration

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
    from tests.gitrepo import git
    return git(flow.sandbox.dev, "rev-parse", "HEAD")


def build_operations(flows, **kw):
    """ManagedWorkflowOperations built exactly as managed_runtime builds it."""
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
    import json as _json
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        _json.dump([flow.profile for flow in flows], f)
    router = build_managed_router(DSN, f.name)
    os.unlink(f.name)
    return router


def agent_call(router, flow, request_id="r1", *, commit=None, summary="done", task="TASK-1", rev=1):
    from modules.access.interface.auth import ManagedPrincipal  # noqa: F401  (principal is resolved by the router)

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


@pytest.fixture
def registry():
    from modules.project.infrastructure.project_registry import ProjectRegistry
    reg = ProjectRegistry(DSN)
    reg.migrate()
    return reg


# --------------------------------------------------------------------------- STOP

async def test_stop_before_report_gives_the_agent_a_blocked_verdict(tmp_path, registry):
    """Legacy parity: STOP must tell the agent to halt, not leave it with a queued status."""
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    flow = make_flow(tmp_path, "stopped", registry)
    router = build_operations([flow])
    store = ManagedReportStorage(DSN)
    assert store.set_stop(flow.project, flow.workflow, True)
    answer = json.loads(await agent_call(router, flow))
    assert answer["verdict"] == "blocked"
    assert "STOP" in answer["assessment"]
    assert used(flow.project) == 0
    # Clearing STOP must not resurrect a request that was already answered "blocked".
    assert store.set_stop(flow.project, flow.workflow, False)
    assert json.loads(await agent_call(router, flow)) == answer


async def test_stop_during_verification_discards_result_budget_and_evidence(tmp_path, registry, monkeypatch):
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    from modules.verification.application.verifier import Verifier

    flow = make_flow(tmp_path, "midstop", registry, budget=5)
    router = build_operations([flow])
    store = ManagedReportStorage(DSN)
    real = Verifier.verify

    def verify_then_stop(self, commit):
        result = real(self, commit)
        assert store.set_stop(flow.project, flow.workflow, True)
        return result

    monkeypatch.setattr(Verifier, "verify", verify_then_stop)
    answer = json.loads(await agent_call(router, flow))
    assert answer["verdict"] == "blocked" and "STOP" in answer["assessment"]
    assert used(flow.project) == 0
    record = store.status(flow.project, flow.workflow, "r1")
    assert record.state == "finalized"
    assert store.coverage_evidence(flow.project, flow.workflow, "x", "y") == []
    import psycopg
    with psycopg.connect(DSN) as db:
        assert db.execute("SELECT evidence FROM managed_report_requests WHERE request_id = 'r1' "
                          "AND project_id = %s", (flow.project,)).fetchone()[0] is None


async def test_stop_is_scoped_to_one_workflow(tmp_path, registry):
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    stopped = make_flow(tmp_path, "a", registry)
    running = make_flow(tmp_path, "b", registry)
    router = build_operations([stopped, running])
    ManagedReportStorage(DSN).set_stop(stopped.project, stopped.workflow, True)
    first, second = await asyncio.gather(agent_call(router, stopped), agent_call(router, running))
    assert json.loads(first)["verdict"] == "blocked"
    assert json.loads(second)["verdict"] in {"done", "continue"}


# ------------------------------------------------------------------------ replay

async def test_replay_conflict_and_restart_never_rerun_verification(tmp_path, registry, monkeypatch):
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportConflict
    from modules.verification.application.verifier import Verifier

    flow = make_flow(tmp_path, "replay", registry, budget=0)
    calls = []
    real = Verifier.verify
    monkeypatch.setattr(Verifier, "verify", lambda self, commit: calls.append(commit) or real(self, commit))
    router = build_operations([flow])
    # Ten simultaneous identical reports: exactly one verification. Duplicates that arrive while the
    # original runs receive its "running" status (they poll get_report_status); the rest get the answer.
    first = await asyncio.gather(*(agent_call(router, flow) for _ in range(10)))
    assert len(calls) == 1
    decided = {a for a in first if "verdict" in json.loads(a)}
    assert len(decided) == 1 and all(json.loads(a).get("status") == "running" for a in set(first) - decided)
    answers = [await agent_call(router, flow)]
    assert answers[0] in decided
    assert json.loads(answers[0])["verdict"] in {"done", "continue"}
    # Same ID, different payload is refused and never executed.
    with pytest.raises(ManagedReportConflict):
        await agent_call(router, flow, summary="different payload")
    assert len(calls) == 1
    # A new runtime instance (restart) still returns the stored answer.
    restarted = build_operations([flow])
    assert await agent_call(restarted, flow) == answers[0]
    assert len(calls) == 1
    # Status never executes anything.
    principal = restarted.authenticate(flow.agent.encode())
    status = json.loads(await restarted.get_report_status(principal, flow.workflow, "r1"))
    assert status["status"] == "finalized" and status["result"] == json.loads(answers[0])
    assert len(calls) == 1


async def test_disconnected_waiter_after_committed_claim(tmp_path, registry, monkeypatch):
    import psycopg

    flow = make_flow(tmp_path, "disconnect", registry, budget=0, done=False)
    other = make_flow(tmp_path, "independent", registry, budget=0)
    router = build_operations([flow, other])
    store = router._operations._store
    committed, release = threading.Event(), threading.Event()
    claim, finalize = store.claim, store.finalize
    finalized = []

    def claim_at_barrier(*args):
        claimed = claim(*args)
        if claimed and claimed.request_id == "disconnect":
            committed.set()
            assert release.wait(60)
        return claimed

    def count_finalize(claimed, *args, **kwargs):
        finalized.append(claimed.request_id)
        return finalize(claimed, *args, **kwargs)

    monkeypatch.setattr(store, "claim", claim_at_barrier)
    monkeypatch.setattr(store, "finalize", count_finalize)
    await router.reconcile_startup()
    waiter = asyncio.create_task(agent_call(router, flow, "disconnect"))
    try:
        assert await asyncio.to_thread(committed.wait, 30)
        key = (flow.project, flow.workflow, "disconnect")
        assert store.status(*key).state == "running"
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert json.loads(await agent_call(router, other, "other"))["verdict"] == "done"

        release.set()
        await wait_until(lambda: store.status(*key).state == "finalized", timeout=60)
        saved = store.status(*key).response
        assert saved["verdict"] == "continue"
        assert json.loads(await agent_call(router, flow, "disconnect")) == saved
        assert finalized.count("disconnect") == 1
        assert store.session_counters(*key[:2])[0] == 1
        with psycopg.connect(DSN) as db:
            assert db.execute(
                "SELECT round_no, fence FROM managed_report_requests "
                "WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)", key,
            ).fetchone() == (1, 2)
        assert json.loads(await agent_call(router, flow, "following"))["verdict"] == "continue"
        assert store.session_counters(*key[:2])[0] == 2
    finally:
        release.set()
        await asyncio.gather(waiter, return_exceptions=True)
        await router.drain()


async def test_invalid_request_ids_and_commits_do_not_reserve_state(tmp_path, registry):
    flow = make_flow(tmp_path, "invalid", registry)
    router = build_operations([flow])
    for bad in ("", "a b", "x" * 129, "../etc", "r1\n"):
        with pytest.raises(ValueError):
            await agent_call(router, flow, bad)
    with pytest.raises(ValueError):
        await agent_call(router, flow, "short-sha", commit=head(flow)[:12])
    import psycopg
    with psycopg.connect(DSN) as db:
        assert db.execute("SELECT count(*) FROM managed_report_requests WHERE project_id = %s",
                          (flow.project,)).fetchone()[0] == 0


# ----------------------------------------------------------------------- fencing

async def test_second_runtime_is_refused_and_lost_lock_fences_the_stale_runtime(tmp_path, registry, monkeypatch):
    import psycopg
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    from modules.verification.application.verifier import Verifier

    flow = make_flow(tmp_path, "fence", registry, budget=5)
    old, new = build_operations([flow]), build_operations([flow])
    old._operations._lock_check_sec = 0.05
    await old._operations.reconcile_startup()
    with pytest.raises(RuntimeError, match="already has an owner"):
        await new._operations.reconcile_startup()

    entered, release = asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    real = Verifier.verify

    def slow_verify(self, commit):
        loop.call_soon_threadsafe(entered.set)
        asyncio.run_coroutine_threadsafe(release.wait(), loop).result(30)
        return real(self, commit)

    monkeypatch.setattr(Verifier, "verify", slow_verify)
    pending = asyncio.create_task(agent_call(old, flow))
    await asyncio.wait_for(entered.wait(), 20)

    # Fault injection: the old runtime's advisory-lock session is killed by the server.
    lock_pid = old._operations._authority.info.backend_pid
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (lock_pid,))
    await wait_until(lambda: old._operations._lost)  # the stale runtime notices and stops itself
    await new._operations.reconcile_startup()  # a new owner now acquires the lock and fences
    store = ManagedReportStorage(DSN)
    assert store.status(flow.project, flow.workflow, "r1").state == "interrupted"

    release.set()
    with pytest.raises(RuntimeError, match="lost ownership"):
        await asyncio.wait_for(pending, 30)
    record = store.status(flow.project, flow.workflow, "r1")
    assert record.state == "interrupted" and record.response is None
    assert used(flow.project) == 0, "a fenced runtime must not spend the project's budget"
    import psycopg as pg
    with pg.connect(DSN) as db:
        assert db.execute("SELECT evidence, verification FROM managed_report_requests WHERE request_id='r1' "
                          "AND project_id = %s", (flow.project,)).fetchone() == (None, None)
    await new._operations.drain()
    await old._operations.drain()


async def wait_until(predicate, timeout=15.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.02)


def kill_lock_session(operations):
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (operations._authority.info.backend_pid,))


async def test_lock_loss_refuses_new_reports_and_stores_nothing(tmp_path, registry):
    import psycopg

    flow = make_flow(tmp_path, "lostnew", registry, budget=5)
    stale, fresh = build_operations([flow]), build_operations([flow])
    stale._operations._lock_check_sec = 0.05
    await stale._operations.reconcile_startup()
    kill_lock_session(stale._operations)
    await wait_until(lambda: stale._operations._lost)

    with pytest.raises(RuntimeError, match="lost ownership"):
        await agent_call(stale, flow, "after-loss")
    with psycopg.connect(DSN) as db:
        assert db.execute("SELECT count(*) FROM managed_report_requests WHERE project_id = %s",
                          (flow.project,)).fetchone()[0] == 0, "a refused report must reserve nothing"
    assert used(flow.project) == 0

    # The new owner serves the same request ID normally; the stale one stays refused.
    await fresh._operations.reconcile_startup()
    assert json.loads(await agent_call(fresh, flow, "after-loss"))["verdict"] == "done"
    with pytest.raises(RuntimeError, match="lost ownership"):
        await agent_call(stale, flow, "after-loss")
    await fresh._operations.drain()
    await stale._operations.drain()


async def test_lock_loss_kills_the_running_verification(tmp_path, registry):
    import time

    # The command may run in its own PID namespace, so liveness is proven by a heartbeat, not a PID.
    beat = tmp_path / "beat"
    script = (f"import time\nwhile True:\n    open({str(beat)!r}, 'w').write(str(time.time()))\n"
              "    time.sleep(0.05)\n")
    flow = make_flow(tmp_path, "lostrun", registry, budget=5, test_script=script)
    flow.profile["test_timeout_sec"] = 120  # only the abort can end the run quickly
    router = build_operations([flow])
    router._operations._lock_check_sec = 0.05
    await router._operations.reconcile_startup()
    pending = asyncio.create_task(agent_call(router, flow))
    await wait_until(lambda: beat.exists() and beat.read_text())
    first = beat.read_text()
    await wait_until(lambda: beat.read_text() != first)  # it is really running

    started = time.monotonic()
    kill_lock_session(router._operations)
    with pytest.raises(RuntimeError, match="lost ownership"):
        await asyncio.wait_for(pending, 30)
    assert time.monotonic() - started < 10, "the run must end long before the 120 s test timeout"

    await asyncio.sleep(0.5)
    stopped = beat.read_text()
    await asyncio.sleep(1.0)
    assert beat.read_text() == stopped, "the verification command is still running"
    assert used(flow.project) == 0
    leftovers = [p for p in Path(tempfile_dir()).glob("supervisor-wt-*")]
    assert leftovers == [], "the temporary worktree must be cleaned up after an abort"
    await router._operations.drain()


def tempfile_dir():
    import tempfile
    return tempfile.gettempdir()


async def test_healthy_runtime_is_not_stopped_by_the_monitor(tmp_path, registry):
    flow = make_flow(tmp_path, "healthy", registry, budget=5)
    router = build_operations([flow])
    router._operations._lock_check_sec = 0.02
    await router._operations.reconcile_startup()
    await asyncio.sleep(0.3)  # many monitor cycles
    assert json.loads(await agent_call(router, flow))["verdict"] == "done"
    assert router._operations._lost is False
    await router._operations.drain()
    assert router._operations._monitor is None and router._operations._lost is False


# ---------------------------------------------------------------------- manifest

async def test_manifest_scope_coverage_and_lineage(tmp_path, registry):
    import psycopg

    flow = make_flow(tmp_path, "manifest", registry, tasks=("TASK-1", "TASK-2"), budget=0, done=True)
    router = build_operations([flow])
    # All TASKS.md rows are ticked, but only TASK-1 has PASS evidence so far: the manifest is not covered.
    first = json.loads(await agent_call(router, flow, "m1", task="TASK-1"))
    assert first["verdict"] == "continue" and "TASK-2" in first["assessment"]
    # Unknown task, stale manifest revision and a task without selection are refused before any evidence.
    with pytest.raises(Exception):
        await agent_call(router, flow, "m2", task="TASK-9")
    with pytest.raises(Exception):
        await agent_call(router, flow, "m3", task="TASK-2", rev=2)
    principal = router.authenticate(flow.agent.encode())
    with pytest.raises(ValueError, match="together"):
        await router.report_and_wait(principal, flow.workflow, "m4", "s", head(flow), "",
                                     task_id="TASK-2", manifest_revision=None)
    # PASS evidence for the second task completes the manifest.
    second = json.loads(await agent_call(router, flow, "m5", task="TASK-2"))
    assert second["verdict"] == "done" and second["assessment"] != first["assessment"]
    with psycopg.connect(DSN) as db:
        rows = db.execute("SELECT request_id, evidence->>'task_id' FROM managed_report_requests "
                          "WHERE project_id = %s AND state = 'finalized' ORDER BY request_id",
                          (flow.project,)).fetchall()
    assert rows == [("m1", "TASK-1"), ("m5", "TASK-2")]


@pytest.mark.parametrize("change", ["legacy_key", "policy", "tool_paths"])
async def test_coverage_requires_current_verifier_profile(tmp_path, registry, change):
    import psycopg

    flow = make_flow(tmp_path, "profile", registry, tasks=("TASK-1", "TASK-2"), budget=0)
    router = build_operations([flow])
    verifier = router._operations._executions[(flow.project, flow.workflow)].verifier
    await agent_call(router, flow, "first", task="TASK-1")
    historical = await agent_call(router, flow, "historical-done", task="TASK-2")
    assert json.loads(historical)["verdict"] == "done"

    if change == "legacy_key":
        with psycopg.connect(DSN) as db:
            db.execute(
                "UPDATE managed_report_requests SET evidence = jsonb_set(evidence, '{profile}', to_jsonb(%s::text)) "
                "WHERE project_id = %s AND workflow_id = %s",
                (verifier.coverage_profile(), flow.project, flow.workflow),
            )
    elif change == "policy":
        verifier.policy = replace(verifier.policy, max_file_mb=verifier.policy.max_file_mb // 2)
    else:
        tools = tmp_path / "tools"
        tools.mkdir()
        verifier.tool_paths = (str(tools),)

    assert await agent_call(router, flow, "historical-done", task="TASK-2") == historical
    gap = json.loads(await agent_call(router, flow, "new-second", task="TASK-2"))
    assert gap["verdict"] == "continue" and "TASK-1" in gap["assessment"]
    await agent_call(router, flow, "new-first", task="TASK-1")
    verified = json.loads(await agent_call(router, flow, "new-completion", task="TASK-2"))
    assert verified["verdict"] == "done"


async def test_done_without_a_manifest_is_never_granted(tmp_path, registry):
    flow = make_flow(tmp_path, "nomanifest", registry, budget=0)
    flow.profile.pop("manifest_path")
    router = build_operations([flow])
    principal = router.authenticate(flow.agent.encode())
    answer = json.loads(await router.report_and_wait(principal, flow.workflow, "n1", "s", head(flow), "",
                                                      task_id=None, manifest_revision=None))
    assert answer["verdict"] == "blocked"


async def test_failing_tests_never_produce_evidence_or_done(tmp_path, registry):
    import psycopg

    flow = make_flow(tmp_path, "failing", registry, budget=0, test_script="raise SystemExit(3)\n")
    router = build_operations([flow])
    answer = json.loads(await agent_call(router, flow))
    assert answer["verdict"] == "continue"
    with psycopg.connect(DSN) as db:
        assert db.execute("SELECT evidence FROM managed_report_requests WHERE project_id = %s",
                          (flow.project,)).fetchone()[0] is None


# ------------------------------------------------------------------------ budget

async def test_budget_is_shared_per_project_and_independent_across_projects(tmp_path, registry):
    import psycopg
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage

    flow = make_flow(tmp_path, "budget", registry, tasks=("TASK-1",), budget=1, done=False, review_timeout=1)
    other = make_flow(tmp_path, "budget-other", registry, budget=1, done=False, review_timeout=1)
    router = build_operations([flow, other])
    store = ManagedReportStorage(DSN)

    async def review_when_pending(target):
        for _ in range(100):
            pending = store.pending_reviews(target.project, target.workflow)
            if pending:
                return pending[0]
            await asyncio.sleep(0.05)

    # Project A spends its single reservation; project B is unaffected.
    task = asyncio.create_task(agent_call(router, flow, "b1"))
    assert await review_when_pending(flow) is not None
    assert await task and used(flow.project) == 1 and used(other.project) == 0
    # A second report in A gets a hard-rule answer with no review reference and no second charge.
    second = json.loads(await agent_call(router, flow, "b2"))
    assert second["verdict"] == "continue" and used(flow.project) == 1
    with psycopg.connect(DSN) as db:
        assert db.execute("SELECT review FROM managed_report_requests WHERE request_id = 'b2' AND project_id = %s",
                          (flow.project,)).fetchone()[0] is None
    task = asyncio.create_task(agent_call(router, other, "b1"))
    assert await review_when_pending(other) is not None
    await task
    assert used(other.project) == 1 and used(flow.project) == 1


async def test_budget_reservation_is_atomic_across_workflows_of_one_project(tmp_path, registry):
    import psycopg
    from modules.project.infrastructure.project_budget import ProjectBudget

    flow = make_flow(tmp_path, "atomic", registry)
    sibling = uuid4()
    with psycopg.connect(DSN) as db:
        db.execute("INSERT INTO project_workflows (project_id, id) VALUES (%s, %s)", (flow.project, sibling))
    budget = ProjectBudget(DSN)
    results = await asyncio.gather(*(asyncio.to_thread(budget.reserve, flow.project, 3) for _ in range(20)))
    assert sum(results) == 3 and used(flow.project) == 3


# ------------------------------------------------------- reviewer authority/context

async def test_review_is_bound_to_project_workflow_digest_and_advisory_actions(tmp_path, registry):
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage

    first = make_flow(tmp_path, "rv-a", registry, done=False, review_timeout=5)
    second = make_flow(tmp_path, "rv-b", registry, done=False, review_timeout=5)
    router = build_operations([first, second])
    store = ManagedReportStorage(DSN)
    reviewer = router.authenticate(first.reviewer.encode())
    foreign = router.authenticate(second.reviewer.encode())

    task = asyncio.create_task(agent_call(router, first, "rv1"))
    pending = []
    for _ in range(100):
        pending = json.loads(await router.list_pending_decisions(reviewer, first.workflow))
        if pending:
            break
        await asyncio.sleep(0.05)
    assert len(pending) == 1
    item = pending[0]
    assert item["context"]["project_id"] == str(first.project)
    assert item["context"]["workflow_id"] == str(first.workflow)
    # Another project's reviewer sees nothing and cannot submit even with the exact IDs and digest.
    with pytest.raises(ValueError):
        await router.list_pending_decisions(foreign, first.workflow)
    assert json.loads(await router.list_pending_decisions(foreign, second.workflow)) == []
    with pytest.raises(ValueError):
        await router.submit_review(foreign, first.workflow, item["decision_id"], "s", item["context_digest"], "continue")
    # Wrong digest, authority-changing action and an agent token are all refused.
    with pytest.raises(ValueError):
        await router.submit_review(reviewer, first.workflow, item["decision_id"], "s", "0" * 64, "continue")
    agent = router.authenticate(first.agent.encode())
    with pytest.raises(ValueError):
        await router.list_pending_decisions(agent, first.workflow)
    with pytest.raises(ValueError):
        await router.report_and_wait(reviewer, first.workflow, "x", "s", head(first), "",
                                     task_id=None, manifest_revision=None)
    await router.submit_review(reviewer, first.workflow, item["decision_id"], "s1", item["context_digest"],
                               "product_change")
    answer = json.loads(await task)
    assert answer["verdict"] == "blocked" and "PO" in answer["assessment"]
    # The reviewer cannot rewrite its decision after the request ended.
    with pytest.raises(ValueError):
        await router.submit_review(reviewer, first.workflow, item["decision_id"], "s2", item["context_digest"], "continue")
    assert store.pending_reviews(first.project, first.workflow) == []


# ------------------------------------------------- shared endpoint: foreign access

async def test_shared_endpoint_rejects_foreign_wrong_role_revoked_and_legacy_credentials(tmp_path, registry):
    first = make_flow(tmp_path, "ep-a", registry, budget=0)
    second = make_flow(tmp_path, "ep-b", registry, budget=0)
    router = build_operations([first, second])
    from server import Config as ServerConfig
    config = ServerConfig(host="127.0.0.1", port=0)
    unknown = str(uuid4())
    ok_args = lambda flow, rid: {"request_id": rid, "workflow_id": str(flow.workflow), "commit": head(flow),
                                 "summary": "s", "task_id": "TASK-1", "manifest_revision": 1}

    with start_server(config, managed_router=router) as (base, _):
        async def call(token, tool, args):
            async with mcp_session(base, token=token) as client:
                result = await client.call_tool(tool, args)
                return result.isError, result.content[0].text

        # Foreign and unknown workflows are indistinguishable to the caller.
        foreign = await call(first.agent, "report_and_wait", ok_args(second, "f1"))
        missing = await call(first.agent, "report_and_wait", {**ok_args(second, "f1"), "workflow_id": unknown})
        assert foreign[0] and missing[0] and foreign[1] == missing[1]
        assert str(second.workflow) not in foreign[1]
        assert (await call(first.agent, "get_report_status",
                           {"request_id": "f1", "workflow_id": str(second.workflow)}))[0]
        # Role separation on the shared endpoint.
        assert (await call(first.reviewer, "report_and_wait", ok_args(first, "f2")))[0]
        assert (await call(first.agent, "list_pending_decisions", {"workflow_id": str(first.workflow)}))[0]
        # The legacy bearer token never reaches managed workflows (and has no workflow authority).
        import httpx
        async with httpx.AsyncClient(headers={"Authorization": "Bearer legacy-token"}) as http:
            assert (await http.post(base + "/mcp", json={})).status_code == 401
        # Nothing was created for any refused call.
        import psycopg
        with psycopg.connect(DSN) as db:
            assert db.execute("SELECT count(*) FROM managed_report_requests WHERE project_id IN (%s, %s)",
                              (first.project, second.project)).fetchone()[0] == 0
        # Each project's own token works on its own workflow.
        good = await call(first.agent, "report_and_wait", ok_args(first, "ok1"))
        assert not good[0] and json.loads(good[1])["verdict"] in {"done", "continue"}
        # A revoked token stops authenticating immediately, even for a request already stored.
        assert registry.revoke_agent_token(first.project, first.agent)
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {first.agent}"}) as http:
            assert (await http.post(base + "/mcp", json={})).status_code == 401
        # The former versioned endpoint is closed even for a valid project token.
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {second.agent}"}) as http:
            assert (await http.post(base + "/v2/mcp", json={})).status_code == 401


# --------------------------------------------------------------- legacy parity

async def test_managed_and_legacy_agree_on_the_hard_rules(tmp_path, registry):
    """Same repository content and commit through both paths must yield the same verdict and rule text."""
    cases = {
        "pass-tasks-left": dict(test_script=PASS_SCRIPT, done=False),
        "fail": dict(test_script="raise SystemExit(3)\n", done=False),
    }
    for label, kw in cases.items():
        flow = make_flow(tmp_path, label, registry, budget=0, **kw)
        legacy_cfg = Config(token="legacy-parity-token", repo_path=flow.sandbox.repo, build_cmd="",
                            test_cmd=command(sys.executable, "t.py"), test_timeout_sec=20, max_rounds=10,
                            max_same_error=3, data_dir=str(tmp_path / f"{label}-legacy"))
        legacy = json.loads(await Engine(legacy_cfg).report_and_wait_v2("p1", "s", head(flow), ""))
        router = build_operations([flow])
        managed = json.loads(await agent_call(router, flow, "p1", summary="s"))
        assert managed["verdict"] == legacy["verdict"], label
        assert managed["assessment"] == legacy["assessment"], label
    # BLOCKED self-report: identical halt behaviour, no verification, no budget.
    flow = make_flow(tmp_path, "blocked", registry, budget=3)
    legacy_cfg = Config(token="legacy-parity-token", repo_path=flow.sandbox.repo, build_cmd="", test_cmd=command(sys.executable, "t.py"),
                        data_dir=str(tmp_path / "blocked-legacy"))
    legacy = json.loads(await Engine(legacy_cfg).report_and_wait_v2("p1", "BLOCKED: need help", head(flow), ""))
    managed = json.loads(await agent_call(build_operations([flow]), flow, "p1", summary="BLOCKED: need help"))
    assert (managed["verdict"], managed["next_instruction"]) == (legacy["verdict"], legacy["next_instruction"])
    assert used(flow.project) == 0
