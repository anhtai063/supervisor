import json

import pytest

from modules.policy.api.manifest import ManifestError, TaskSelection, parse_manifest
from testkit.gitrepo import Sandbox, git
from tests.support.manifest import MARKERS, OPTIONAL, REQUIRED, SPEC, manifest
from modules.verification.testing.execution import build_process_execution
from modules.verification.testing.verifier import Verifier


@pytest.fixture
def pilot(tmp_path):
    sb = Sandbox(tmp_path)
    baseline = git(sb.dev, "rev-parse", "HEAD")
    spec = manifest(REQUIRED, OPTIONAL, baseline=baseline)
    cfg = sb.config()
    verifier = Verifier(cfg.repo_path, cfg.build_cmd, cfg.test_cmd, cfg.test_timeout_sec,
                        execution_factory=build_process_execution)
    return sb, cfg, verifier, baseline, spec


async def test_scoped_mcp_report_validates_direct_marker_and_fingerprints_task(pilot, schema_dsn, tmp_path):
    import psycopg
    from tests.support.mcp import managed_server, mcp_session

    sb, _, _, _, spec = pilot
    source = tmp_path / SPEC
    source.write_text(spec, encoding="utf-8")
    commit = sb.commit({SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n"})
    with managed_server(schema_dsn, sb, manifest_path=str(source)) as target:
        async with mcp_session(target.base, token=target.agent) as session:
            report = {"request_id": "scoped", "summary": "done", "commit": commit,
                      "workflow_id": str(target.workflow), "task_id": "T01", "manifest_revision": 1}
            first = await session.call_tool("report_and_wait", report)
            assert not first.isError
            assert json.loads(first.content[0].text)["verdict"] == "continue"
            replay = await session.call_tool("report_and_wait", report)
            assert replay.content[0].text == first.content[0].text
            different_task = await session.call_tool("report_and_wait", {**report, "task_id": "T02"})
            assert different_task.isError and "different payload" in different_task.content[0].text
    with psycopg.connect(schema_dsn) as db:
        row, = db.execute("SELECT workflow_id, evidence, response FROM managed_report_requests").fetchall()
        workflow, evidence, response = row
        assert workflow == target.workflow
        assert response == json.loads(first.content[0].text)
        assert evidence["profile"].startswith("managed-coverage-v2:")
        assert evidence == {
            "manifest_revision": 1, "manifest_digest": parse_manifest(spec).digest,
            "task_id": "T01", "task_revision": 1, "commit_oid": commit, "profile": evidence["profile"],
        }


@pytest.mark.parametrize("failure", ["test", "transaction"])
async def test_failed_verification_or_transaction_never_creates_evidence(pilot, schema_dsn, tmp_path, failure):
    import psycopg
    from tests.support.mcp import managed_server, mcp_session

    sb, _, _, _, spec = pilot
    source = tmp_path / SPEC
    source.write_text(spec, encoding="utf-8")
    files = {SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n"}
    if failure == "test":
        files["FAIL"] = "server test failed"
    commit = sb.commit(files)
    with managed_server(schema_dsn, sb, manifest_path=str(source)) as target:
        if failure == "transaction":
            with psycopg.connect(schema_dsn) as db:
                db.execute("ALTER TABLE managed_report_requests ADD CONSTRAINT fail_evidence CHECK (evidence IS NULL)")
        async with mcp_session(target.base, token=target.agent) as session:
            result = await session.call_tool("report_and_wait", {
                "workflow_id": str(target.workflow), "request_id": "attempt", "summary": "done", "commit": commit,
                "test_output": "pretend PASS", "task_id": "T01", "manifest_revision": 1,
            })
            assert result.isError == (failure == "transaction")
            if failure == "test":
                assert json.loads(result.content[0].text)["verdict"] == "continue"
    with psycopg.connect(schema_dsn) as db:
        row, = db.execute("SELECT state, evidence, response FROM managed_report_requests").fetchall()
        assert row[0] == ("finalized" if failure == "test" else "interrupted")
        assert row[1] is None
        assert (row[2] is None) == (failure == "transaction")


def test_rejects_wrong_revision_sha_inherited_and_multiple_markers(pilot):
    sb, _, verifier, _, spec = pilot
    approved = parse_manifest(spec)
    task = TaskSelection("T01", 1)
    direct = sb.commit({SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n"})
    inherited = sb.commit({})
    multiple = sb.commit({MARKERS: "# Task Completions\n- T01@1\n- T02@1\n- T03@1\n"})
    assert verifier.validate_task_commit(approved, task, direct).task_id == "T01"
    for sha in (inherited, multiple):
        with pytest.raises(ManifestError, match="exactly one"):
            verifier.validate_task_commit(approved, task, sha)
    with pytest.raises(ManifestError, match="wrong manifest revision"):
        verifier.validate_task_commit(approved, TaskSelection("T01", 2), direct)
    with pytest.raises(ManifestError, match="full commit SHA"):
        verifier.validate_task_commit(approved, task, direct[:12])
    with pytest.raises(ManifestError, match="commit unavailable"):
        verifier.validate_task_commit(approved, task, "f" * 40)


def test_rejects_merge_history(pilot):
    sb, _, verifier, baseline, spec = pilot
    git(sb.dev, "checkout", "-qb", "side", baseline)
    git(sb.dev, "commit", "--allow-empty", "-qm", "side")
    git(sb.dev, "checkout", "-q", "main")
    sb.commit({SPEC: spec})
    git(sb.dev, "merge", "--no-ff", "--no-edit", "side")
    candidate = sb.commit({MARKERS: "# Task Completions\n- T01@1\n"})
    with pytest.raises(ManifestError, match="linear history"):
        verifier.validate_task_commit(parse_manifest(spec), TaskSelection("T01", 1), candidate)
