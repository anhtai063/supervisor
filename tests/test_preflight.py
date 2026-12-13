import hashlib
import json
import os
import sys
import time
from dataclasses import asdict
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import httpx
import pytest

from modules.bootstrap.infrastructure.postgres_migrations import POSTGRES_MIGRATIONS, migrate_postgres
from modules.bootstrap.interface.server import Config
from tests.conftest import start_server
from tests.gitrepo import Sandbox, command, git


@pytest.fixture
def registry():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")
    from modules.project.infrastructure.project_registry import ProjectRegistry

    registry = ProjectRegistry(dsn)
    migrate_postgres(dsn)
    return dsn, registry


def register(registry, remote):
    from modules.project.domain.registration import ProjectRegistration

    project, workflow = uuid4(), uuid4()
    registry.register(ProjectRegistration(project, f"preflight-{project}", "Preflight", "", remote, "main"), workflow)
    return project, workflow, registry.issue_agent_token(project)


def test_verifier_fingerprint_preserves_persisted_preflight_format():
    from modules.verification.infrastructure.isolated_executor import ExecutionPolicy
    from modules.bootstrap.infrastructure.process_execution import build_process_execution
    from modules.verification.application.verifier import Verifier

    settings = {"scope_filesystem": True, "require_namespaces": True, "export_tree": True}
    restricted = Verifier("repo", "build", "test", 20, expected_branch="main",
                          policy=ExecutionPolicy(network="none", **settings), tool_paths=("tools",),
                          execution_factory=build_process_execution)
    loopback = Verifier("repo", "build", "test", 20, expected_branch="main",
                        policy=ExecutionPolicy(network="loopback", **settings), tool_paths=("tools",),
                        execution_factory=build_process_execution)
    previous_values = (restricted.coverage_profile(), asdict(restricted.policy), restricted.tool_paths)
    previous_digest = hashlib.sha256(json.dumps(previous_values, sort_keys=True, default=str).encode()).hexdigest()
    assert restricted.execution_policy_fingerprint() == previous_digest
    assert restricted.managed_coverage_profile() == f"managed-coverage-v2:{previous_digest}"
    assert restricted.coverage_profile() == loopback.coverage_profile()
    assert restricted.managed_coverage_profile() != loopback.managed_coverage_profile()



def test_migration_019_upgrades_existing_registry_and_preserves_reports(tmp_path):
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from psycopg.types.json import Jsonb

    from modules.project.infrastructure import project_registry

    schema = f"preflight_upgrade_{uuid4().hex}"
    migrations = tmp_path / "postgres_migrations"
    migrations.mkdir()
    for migration in POSTGRES_MIGRATIONS.glob("*.sql"):
        if int(migration.name.split("_", 1)[0]) <= 18:
            (migrations / migration.name).write_bytes(migration.read_bytes())

    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            isolated_dsn = make_conninfo(dsn, options=f"-c search_path={schema}")
            registry = project_registry.ProjectRegistry(isolated_dsn)
            migrate_postgres(isolated_dsn, directory=migrations)
            with psycopg.connect(isolated_dsn) as db:
                assert db.execute("SELECT max(version), to_regclass('preflight_runs') "
                                  "FROM supervisor_schema_migrations").fetchone() == (18, None)

            project, workflow, _ = register(registry, "https://example.test/supervisor")
            response = {"status": "pass", "commit": "a" * 40}
            with psycopg.connect(isolated_dsn) as db:
                db.execute("""
                    INSERT INTO managed_report_requests
                        (project_id, workflow_id, request_id, fingerprint, state, response)
                    VALUES (%s, %s, 'existing', %s, 'finalized', %s)
                    """, (project, workflow, b"0" * 32, Jsonb(response)))

            for _ in range(2):
                migrate_postgres(isolated_dsn)
                with psycopg.connect(isolated_dsn) as db:
                    assert db.execute("SELECT version FROM supervisor_schema_migrations ORDER BY version").fetchall() == [
                        (version,) for version in range(1, 30)
                    ]
                    assert db.execute("SELECT to_regclass('preflight_dispatch')::text").fetchone() == (
                        "preflight_dispatch",
                    )
                    assert db.execute("SELECT count(*) FROM preflight_runs").fetchone() == (0,)
                    assert db.execute("SELECT response FROM managed_report_requests").fetchone() == (response,)
                    assert registry.get_workflow(project, workflow) is not None
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_preflight_postgres_limits_reclaim_and_fencing(registry):
    from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
    from modules.verification.infrastructure.preflight_queue import PreflightQueue

    dsn, registry = registry
    a = register(registry, "https://example.test/a")
    b = register(registry, "https://example.test/b")
    queue = PreflightQueue(dsn, parallel=2, per_project=1)
    for binding, request in ((a, "first"), (a, "second"), (b, "first")):
        project, workflow, token = binding
        queue.register((project, workflow, request), hashlib.sha256(token.encode()).digest(),
                       "feature/TASK-1", "a" * 40, "profile")

    with ThreadPoolExecutor(max_workers=3) as workers:
        claims = list(workers.map(lambda _: queue.claim(), range(3)))
    assert {claim.project for claim in claims if claim} == {a[0], b[0]}
    assert claims.count(None) == 1
    first = next(claim for claim in claims if claim and claim.project == a[0])
    assert first.request == "first"
    with queue.connect() as db:
        db.execute("""
            UPDATE preflight_runs SET lease_until = clock_timestamp() - interval '1 second'
            WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
        """, first.key)
    recovered = queue.claim()
    assert recovered.key == first.key
    assert recovered.fence == first.fence + 1
    assert not queue.renew(first)
    assert not queue.finish(first, {"status": "stale"})
    assert queue.finish(recovered, {"status": "pass"})
    assert queue.status(recovered.key)["result"] == {"status": "pass"}
    following = queue.claim()
    assert following.project == a[0] and following.request == "second"
    storage = ManagedReportStorage(dsn)
    storage.set_stop(*a[:2], True)
    storage.set_stop(*a[:2], False)
    assert not queue.renew(following)
    assert not queue.finish(following, {"status": "pass"})
    with queue.connect() as db:
        db.execute("""
            UPDATE preflight_runs SET lease_until = clock_timestamp() - interval '1 second'
            WHERE (project_id, workflow_id, request_id) = (%s, %s, %s)
        """, following.key)
    assert queue.claim() is None
    assert queue.status(following.key)["result"]["code"] == "authorization_or_stop"
    other = next(claim for claim in claims if claim and claim.project == b[0])
    assert queue.finish(other, {"status": "pass"})


def test_preflight_mcp_concurrent_verifier_and_retry(registry, tmp_path, monkeypatch):
    from modules.verification.infrastructure.verifier_execution import ProcessExecution
    from modules.verification.infrastructure.isolated_executor import scoping_available
    from modules.bootstrap.infrastructure.managed_runtime import build_managed_router

    # Windows/containers without Linux namespaces still exercise real Git, export,
    # subprocesses and MCP for synthetic fixture programs. Production stays fail-closed.
    if not scoping_available():
        assert not os.getenv("TEST_PREFLIGHT_REQUIRE_NAMESPACES"), "Linux namespace isolation unavailable"
        monkeypatch.setattr(ProcessExecution, "wrap_command", staticmethod(lambda args, *_: args))

    dsn, registry = registry
    profiles, requests = [], []
    for label in ("first", "second"):
        repo = Sandbox(tmp_path / label)
        project, workflow, token = register(registry, repo.origin)
        manifest = tmp_path / f"{label}-manifest.md"
        baseline = git(repo.repo, "rev-parse", "HEAD")
        manifest.write_text(f"# Task Manifest\nRevision: 1\nBaseline: {baseline}\n"
                            "- [required] TASK-1@1: Review the current diff\n", encoding="utf-8")
        profile = {"project_id": str(project), "workflow_id": str(workflow), "repo_path": repo.repo,
                   "manifest_path": str(manifest),
                   "build_cmd": command(sys.executable, "build_check.py"),
                   "test_cmd": command(sys.executable, "test_check.py"),
                   "test_timeout_sec": 20,
                   "isolation": {"scope_filesystem": True, "require_namespaces": True, "export_tree": True,
                                 "network": "none"}}
        profiles.append(profile)
        for index in (1, 2) if label == "first" else (1,):
            identity = f"{label}-{index}"
            sha = repo.commit({
                "TASKS.md": None,
                "identity": identity,
                "build_check.py": "from pathlib import Path\nimport time\n"
                    "assert not Path('.git').exists()\ntime.sleep(2)\nPath('built').write_text(Path('identity').read_text())\n",
                "test_check.py": "from pathlib import Path\n"
                    f"assert Path('built').read_text() == Path('identity').read_text() == {identity!r}\n",
            })
            branch = f"feature/TASK-{index}"
            git(repo.dev, "push", "origin", f"{sha}:refs/heads/{branch}")
            requests.append((token, {"workflow_id": str(workflow), "request_id": identity,
                                     "branch": branch, "commit": sha}))

    monkeypatch.setenv("SUPERVISOR_PREFLIGHT_BRANCH_PREFIXES", json.dumps(
        {profile["workflow_id"]: "feature/" for profile in profiles}
    ))
    monkeypatch.setenv("SUPERVISOR_PREFLIGHT_PER_PROJECT", "2")
    config_file = tmp_path / "profiles.json"
    config_file.write_text(json.dumps(profiles))
    router = build_managed_router(dsn, str(config_file))
    queue = router.preflight.queue
    last = requests[-1][1]
    first_workflow = UUID(requests[0][1]["workflow_id"])
    router.github_reviews[first_workflow] = SimpleNamespace(read=lambda _, number, evidence, *, review_branch: {
        "number": number, "task": evidence["task_id"], "commit": evidence["commit"],
        "criteria": evidence["criteria"],
    })
    finish = queue.finish
    expired_attempts = []

    def expire_before_first_completion(claim, result):
        if claim.request == last["request_id"] and claim.fence == 1:
            with queue.connect() as db:
                db.execute("""
                    UPDATE preflight_runs SET lease_until = clock_timestamp() - interval '1 second'
                    WHERE (project_id, workflow_id, request_id) = (%s, %s, %s) AND fence = %s
                """, (*claim.key, claim.fence))
            expired_attempts.append(finish(claim, result))
            return expired_attempts[-1]
        return finish(claim, result)

    monkeypatch.setattr(queue, "finish", expire_before_first_completion)
    config = Config(host="127.0.0.1", port=0)
    with start_server(config, managed_router=router) as (url, _):
        def call(token, name, args):
            response = httpx.post(f"{url}/mcp", headers={
                "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-03-26",
            }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": name, "arguments": args}})
            response.raise_for_status()
            if response.headers["content-type"].startswith("text/event-stream"):
                body = json.loads(next(line[6:] for line in response.text.splitlines() if line.startswith("data: ")))
            else:
                body = response.json()
            result = body["result"]
            if result.get("isError"):
                return result["content"][0]["text"]
            return json.loads(result["content"][0]["text"])

        first_token, first = requests[0]
        with ThreadPoolExecutor(max_workers=3) as workers:
            futures = [workers.submit(call, token, "start_preflight", args)
                       for token, args in (*requests[:2], requests[0])]
            assert all(f.result()["status"] in ("queued", "running") for f in futures)
        assert "already used" in call(first_token, "start_preflight", {**first, "commit": "a" * 40})
        assert "unavailable" in call(requests[-1][0], "get_preflight_status",
                                     {key: first[key] for key in ("workflow_id", "request_id")})
        overlap = False
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not overlap:
            with router.preflight.queue.connect() as db:
                overlap = db.execute("""
                    SELECT count(*) FROM preflight_runs WHERE workflow_id = %s AND state = 'running'
                """, (first["workflow_id"],)).fetchone()[0] == 2
            if not overlap:
                time.sleep(0.1)
        assert overlap
        assert call(requests[-1][0], "start_preflight", requests[-1][1])["status"] in ("queued", "running")
        while time.monotonic() < deadline:
            results = [call(token, "get_preflight_status", {key: args[key] for key in ("workflow_id", "request_id")})
                       for token, args in requests]
            if all(result["status"] == "finished" for result in results):
                break
            time.sleep(0.1)
        for result, (_, args) in zip(results, requests):
            assert result["status"] == "finished", results
            assert result["result"]["status"] == "pass", result
            assert result["result"]["resolved_commit"] == args["commit"]
        assert expired_attempts == [False]
        assert call(first_token, "start_preflight", first) == results[0]
        review = {"workflow_id": first["workflow_id"], "request_id": first["request_id"],
                  "pull_number": 10, "task_id": "TASK-1", "manifest_revision": 1}
        assert call(first_token, "get_github_review_context", review) == {
            "number": 10, "task": "TASK-1", "commit": first["commit"], "criteria": "Review the current diff",
        }
        assert "unavailable" in call(requests[-1][0], "get_github_review_context", review)
        with pytest.raises(httpx.HTTPStatusError) as denied:
            call("not-a-project-token", "get_github_review_context", review)
        assert denied.value.response.status_code == 401
        assert "approved task manifest" in call(
            first_token, "get_github_review_context", {**review, "manifest_revision": 2},
        )
        from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage

        principal = registry.authenticate(first_token.encode())
        storage = ManagedReportStorage(dsn)
        storage.set_stop(principal.project_id, first_workflow, True)
        storage.set_stop(principal.project_id, first_workflow, False)
        assert "current matching preflight PASS" in call(first_token, "get_github_review_context", review)
        with router.preflight.queue.connect() as db:
            assert db.execute("SELECT fence FROM preflight_runs WHERE (workflow_id, request_id) = (%s, %s)",
                              (first["workflow_id"], first["request_id"])).fetchone() == (1,)
            assert db.execute("SELECT fence FROM preflight_runs WHERE (workflow_id, request_id) = (%s, %s)",
                              (last["workflow_id"], last["request_id"])).fetchone() == (2,)
            assert db.execute("SELECT count(*) FROM managed_report_requests WHERE workflow_id = %s",
                              (first["workflow_id"],)).fetchone() == (0,)
