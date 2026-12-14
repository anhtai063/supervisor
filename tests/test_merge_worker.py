"""Exercise durable merge dispatch, STOP and recovery using disposable PostgreSQL."""
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import UUID

import httpx
import psycopg
import pytest

from modules.access.domain.identity import credential_digest
from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.project.application.project_routing import ProjectWorkflow
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.verification.application.merge import MergeWorker
from modules.verification.application.actions import Actions
from modules.verification.application.preflight import Preflight
from modules.verification.application.review_submission import ReviewSubmissions
from modules.verification.infrastructure.merge_queue import MergeQueue
from modules.verification.infrastructure.preflight_queue import PreflightQueue
from tests.test_management_api import ADMIN, _login, _register

HEAD, BASE, TREE, RELEASE = (c * 40 for c in "abcd")


class Provider:
    allow_pr_submission = True

    def __init__(self, scenario):
        self.scenario = scenario
        self.calls = []
        self.main = BASE

    def repository(self, project, original):
        self.original = original
        return nullcontext(self)

    def read(self, *args, **kwargs):
        result = dict(self.original, status="approved", reviews=[{"state": "approved", "review_id": 1}])
        if self.scenario == "veto":
            result["status"] = "changes_requested"
        if self.scenario == "stale":
            result["base_sha"] = HEAD
        return result

    def prepare(self):
        return TREE

    def merge(self):
        self.calls.append("merge")
        if self.scenario == "crash":
            raise httpx.ReadTimeout("before write")
        if self.original["target_branch"] == "main":
            self.main = RELEASE
        if self.scenario == "timeout":
            raise httpx.ReadTimeout("after write")
        return RELEASE

    def protection(self, branch, review):
        assert branch == "main" and not review

    def merged_commit(self, tree):
        assert tree == TREE
        return None if self.scenario == "crash" else RELEASE

    def tip(self, branch):
        return self.main

    def confirm_merged_reviews(self, *args):
        return self.scenario != "withdrawn"

    def promote(self, sha):
        self.calls.append("promote")
        self.main = sha
        if self.scenario == "lost_promotion":
            raise httpx.ReadTimeout("after promotion")


@pytest.mark.parametrize("scenario", [
    "direct", "integration", "stop", "veto", "stale", "timeout", "crash", "withdrawn", "lost_promotion",
    "actions", "actions_stop", "actions_lost", "actions_old", "actions_app",
])
async def test_durable_merge(schema_dsn, scenario, monkeypatch):
    migrate_postgres(schema_dsn)
    registry = ProjectRegistry(schema_dsn)
    admin = _login(schema_dsn, ADMIN)
    row = _register(admin, "merge")
    project, workflow = UUID(row["id"]), UUID(row["workflow_id"])
    key = (project, workflow, "merge-test")
    mode = "integration" if scenario in ("integration", "withdrawn", "lost_promotion") else "direct"
    target = "main" if mode == "direct" else "review"
    path = f"/api/admin/projects/{project}"
    assert admin.post(path + "/release-branches", json={
        "review_branch": target, "main_branch": "main", "mode": mode, "auto_merge": True,
    }).status_code == 200
    registration = registry.get_workflow(project, workflow)
    context = ProjectWorkflow(registration, workflow)
    provider = Provider(scenario)
    queue = PreflightQueue(schema_dsn)
    monkeypatch.setattr(queue, "connect", lambda: psycopg.connect(schema_dsn))
    verifier = SimpleNamespace(expected_remote=registration.git_remote, execution_policy_fingerprint=lambda: "fp",
                               policy=SimpleNamespace(export_tree=True, scope_filesystem=True, require_namespaces=True))
    def verify_snapshot(manifest, sha):
        assert sha == HEAD and manifest.digest == "digest"

    verifier.coverage_snapshot = verify_snapshot
    task = SimpleNamespace(task_id="DOCS", revision=1, criteria="verify")
    execution = SimpleNamespace(verifier=verifier, manifest=SimpleNamespace(tasks=[task], digest="digest", revision=4))
    preflight = Preflight(queue, registry, lambda _: execution, {workflow: "feature/"}, lambda: True,
                          database_error=psycopg.Error)
    submissions = ReviewSubmissions(registry, preflight, {workflow: provider}, database_errors=(psycopg.Error,))
    settings = submissions.settings(context)
    assert not settings["stop_active"] and settings["task_ids"] == ["DOCS"]
    digest = credential_digest(registry.issue_agent_token(project))
    await submissions.submit(context, digest, key[2], "feature/docs", HEAD, "DOCS", 4)
    assert queue.finish(queue.claim(), {"status": "pass", "resolved_commit": HEAD})
    evidence = preflight.review_evidence(context, key[2], "DOCS", 4)
    original = dict(evidence, review_marker="marker", repository_id=123, pull_number=4, project_id=str(project),
                    workflow_id=str(workflow), head_sha=HEAD, base_sha=BASE, target_branch=target,
                    review_branch_revision=1, status="pending", reviews=[])
    queue.finish_submission(key, {"status": "ready", "context": original})
    worker = MergeWorker(submissions, MergeQueue(queue.connect), {workflow: (provider, "main", target, provider)})
    # The API must be able to own its separate runtime lock simultaneously.
    with queue.connect() as listener, worker.queue.elected() as owner:
        listener.execute("SELECT pg_advisory_xact_lock(1733795847)")
        assert owner is not None and not worker.tick()
    if scenario in ("stop", "actions_stop"):
        for active in [True, False]:
            assert admin.post(path + f"/workflows/{workflow}/stop", json={"active": active}).status_code == 200
    if scenario.startswith("actions"):
        service = Actions(worker, {123: (workflow, "main")})
        claims = dict(run_id="54", repository_id="123", ref="refs/heads/main", sha=BASE, exp=4102444800)
        if scenario == "actions_app":
            with queue.connect() as db:
                db.execute("""UPDATE preflight_runs SET merge_result='{"state":"dispatching"}'""")
            assert service.process(claims, report=False) is None
            assert not provider.calls
            return
        if scenario == "actions_old":
            claims["sha"] = RELEASE
            assert service.process(claims, report=False) is None
            assert queue.submission_status(key)["merge"]["state"] == "waiting"
            with queue.connect() as db:
                db.execute("UPDATE preflight_runs SET merge_checked_at=NULL")
            provider.main = RELEASE
            with pytest.raises(ValueError):
                service.process(claims, report=False)
            assert queue.submission_status(key)["merge"]["state"] == "blocked"
            return
        if scenario == "actions_stop":
            with pytest.raises(ValueError):
                service.process(claims, report=False)
            assert queue.submission_status(key)["merge"]["state"] == "blocked"
            assert not provider.calls
            return
        assert service.process(claims, report=False) == dict(
            pull_number=4, target_branch="main", repository_id=123, base_sha=BASE, head_sha=HEAD)
        assert not provider.calls
        assert service.process(claims, report=False) is None
        assert service.process(dict(claims, run_id="55"), report=True) is None
        assert queue.submission_status(key)["merge"]["state"] == "dispatching"
        with queue.connect() as db:
            db.execute("UPDATE preflight_runs SET merge_checked_at=NULL")
        assert not worker.tick()
        provider.main = RELEASE
        if scenario == "actions_lost":
            with queue.connect() as db:
                db.execute("UPDATE preflight_runs SET merge_checked_at=NULL")
            assert service.process(dict(claims, run_id="56", sha=RELEASE), report=False) is None
        else:
            assert service.process(claims, report=True) is None
        assert queue.submission_status(key)["merge"] == {"state": "completed", "sha": RELEASE}
        assert not provider.calls
        return
    if scenario in ("timeout", "crash", "lost_promotion"):
        with pytest.raises(httpx.ReadTimeout):
            worker.tick()
        with queue.connect() as db:
            db.execute("UPDATE preflight_runs SET merge_checked_at=NULL")
    assert worker.tick()
    merge = queue.submission_status(key)["merge"]
    if scenario in ("stop", "stale", "veto"):
        assert not provider.calls and merge["state"] == "blocked"
    elif scenario in ("withdrawn", "crash"):
        assert provider.calls == ["merge"] and provider.main == BASE
        assert merge["state"] == ("blocked" if scenario == "withdrawn" else "reconciling")
    else:
        assert merge == {"state": "completed", "sha": RELEASE}
        assert provider.calls == (["merge"] if mode == "direct" else ["merge", "promote"])
    assert not worker.tick()
