import json

import pytest

from storage import Storage
from task_manifest import ManifestError, TaskSelection, parse_manifest
from tests.conftest import start_server
from tests.gitrepo import Sandbox, git
from tests.test_ping import mcp_session
from tests.test_task_manifest import OPTIONAL, REQUIRED, manifest
from verifier import Verifier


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
    sb, cfg, _, _, spec = pilot
    Storage(cfg.data_dir).approve_manifest(1, spec)
    commit = sb.commit({SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n"})
    with start_server(cfg) as (base, _):
        async with mcp_session(base + "/v2") as session:
            report = {"request_id": "scoped", "summary": "done", "commit": commit,
                      "task_id": "T01", "manifest_revision": 1}
            first = await session.call_tool("report_and_wait", report)
            assert not first.isError
            assert json.loads(first.content[0].text)["verdict"] == "continue"
            different_task = await session.call_tool("report_and_wait", {**report, "task_id": "T02"})
            assert different_task.isError and "different payload" in different_task.content[0].text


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
