import json
import sqlite3
from contextlib import closing

import pytest

from modules.legacy.storage import Storage, StorageError, connect
from modules.policy.domain.task_manifest import ManifestError, TaskSelection, parse_manifest
from tests.conftest import start_server
from tests.gitrepo import Sandbox, git
from tests.support.mcp import mcp_session
from tests.test_task_manifest import OPTIONAL, REQUIRED, manifest
from modules.verification.application.verifier import Verifier


MARKERS = "TASK_COMPLETIONS.md"
SPEC = "TASK_MANIFEST.md"


@pytest.fixture
def pilot(tmp_path):
    sb = Sandbox(tmp_path)
    baseline = git(sb.dev, "rev-parse", "HEAD")
    spec = manifest(REQUIRED, OPTIONAL, baseline=baseline)
    cfg = sb.config(host="127.0.0.1", port=0)
    verifier = Verifier(cfg.repo_path, cfg.build_cmd, cfg.test_cmd, cfg.test_timeout_sec)
    return sb, cfg, verifier, baseline, spec


async def test_scoped_mcp_report_validates_direct_marker_and_fingerprints_task(pilot):
    sb, cfg, verifier, _, spec = pilot
    store = Storage(cfg.data_dir)
    store.approve_manifest(1, spec)
    commit = sb.commit({SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n"})
    with start_server(cfg) as (base, _):
        async with mcp_session(base + "/v2") as session:
            report = {"request_id": "scoped", "summary": "done", "commit": commit,
                      "task_id": "T01", "manifest_revision": 1}
            first = await session.call_tool("report_and_wait", report)
            assert not first.isError
            assert json.loads(first.content[0].text)["verdict"] == "continue"
            replay = await session.call_tool("report_and_wait", report)
            assert replay.content[0].text == first.content[0].text
            different_task = await session.call_tool("report_and_wait", {**report, "task_id": "T02"})
            assert different_task.isError and "different payload" in different_task.content[0].text
    with closing(connect(store.path, "ro")) as db:
        rows = db.execute(
            "SELECT workflow_id, manifest_revision, task_id, task_revision, commit_oid, verification_profile, "
            "requests.response_json FROM coverage_evidence JOIN requests USING(workflow_id, session_no, round_no)",
        ).fetchall()
        assert [tuple(row) for row in rows] == [
            (1, 1, "T01", 1, commit, verifier.coverage_profile(), first.content[0].text),
        ]
    assert len(store.recent()) == 1


@pytest.mark.parametrize("failure", ["test", "transaction"])
async def test_failed_verification_or_transaction_never_creates_evidence(pilot, monkeypatch, failure):
    from modules.legacy.engine import Engine

    sb, cfg, verifier, _, spec = pilot
    engine = Engine(cfg, verifier)
    store = engine.storage
    store.approve_manifest(1, spec)
    files = {SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n"}
    if failure == "test":
        files["FAIL"] = "server test failed"
    commit = sb.commit(files)

    def report():
        return engine.report_and_wait_v2("attempt", "done", commit, test_output="pretend PASS",
                                         task_id="T01", manifest_revision=1)

    if failure == "transaction":
        def fail_commit(db):
            assert db.execute("SELECT count(*) FROM coverage_evidence").fetchone()[0] == 1
            raise sqlite3.OperationalError("synthetic transaction failure")

        monkeypatch.setattr(store, "_commit", fail_commit)
        with pytest.raises(StorageError, match="not confirmed durable"):
            await report()
    else:
        assert json.loads(await report())["verdict"] == "continue"
    with closing(connect(store.path, "ro")) as db:
        assert db.execute("SELECT count(*) FROM coverage_evidence").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == (failure == "test")
        assert db.execute("SELECT state FROM requests").fetchone()[0] == (
            "finalized" if failure == "test" else "reconcile"
        )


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
