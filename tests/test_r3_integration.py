import json

import psycopg

from tests.gitrepo import Sandbox, git
from tests.support.mcp import managed_server, mcp_session
from tests.test_r2_integration import restart
from tests.test_task_commit import MARKERS, SPEC
from tests.test_task_manifest import REQUIRED, manifest


def evidence_by_task(dsn, target):
    with psycopg.connect(dsn) as db:
        return dict(db.execute(
            "SELECT evidence->>'task_id', evidence->>'commit_oid' FROM managed_report_requests "
            "WHERE project_id = %s AND workflow_id = %s AND state = 'finalized' AND evidence IS NOT NULL",
            (target.project, target.workflow),
        ).fetchall())


async def test_pilot_gdc_001_requires_the_original_t07_completion_commit(tmp_path, schema_dsn):
    sb = Sandbox(tmp_path)
    baseline = git(sb.dev, "rev-parse", "HEAD")
    tasks = [f"T{number:02d}" for number in range(1, 11)]
    spec = manifest(*(f"- [required] {task}@1: verify {task}" for task in tasks), baseline=baseline)
    markers = "# Task Completions\n"
    commits = {}
    for task in tasks:
        markers += f"- {task}@1\n"
        changes = {SPEC: spec, MARKERS: markers}
        if task == "T10":
            changes["TASKS.md"] = "".join(f"- [x] {item}\n" for item in tasks)
        commits[task] = sb.commit(changes)

    approved = tmp_path / "approved.md"
    approved.write_text(spec, encoding="utf-8")

    def scoped(task, *, sha=None, rev=1, request_id=None):
        return {"workflow_id": str(target.workflow), "request_id": request_id or task, "summary": "complete", "commit": sha or commits[task],
                "task_id": task, "manifest_revision": rev, "test_output": "client says pass"}

    with managed_server(schema_dsn, sb, manifest_path=str(approved), max_rounds=20) as target:
        async with mcp_session(target.base, token=target.agent) as session:
            for task in tasks:
                if task == "T07":
                    continue
                reported = await session.call_tool("report_and_wait", scoped(task))
                assert not reported.isError, reported.content
            gap = json.loads(reported.content[0].text)
            assert gap["verdict"] == "continue"
            assert gap["assessment"] == "Missing PASS evidence for: T07"
            assert len(evidence_by_task(schema_dsn, target)) == 9

            invalid_reports = [
                (scoped("T07", sha=commits["T10"], request_id="inherited"), "exactly one"),
                (scoped("T07", rev=2, request_id="wrong-revision"), "wrong manifest revision"),
                (scoped("T07", sha=commits["T07"][:12], request_id="short-sha"), "full commit SHA"),
            ]
            for payload, error in invalid_reports:
                rejected = await session.call_tool("report_and_wait", payload)
                assert rejected.isError and error in rejected.content[0].text
            duplicate = await session.call_tool("report_and_wait", scoped("T10"))
            assert duplicate.content[0].text == reported.content[0].text
            assert len(evidence_by_task(schema_dsn, target)) == 9

            recovered = await session.call_tool("report_and_wait", scoped("T07"))
            assert not recovered.isError
            completed = await session.call_tool("report_and_wait", {
                "workflow_id": str(target.workflow), "request_id": "completion", "summary": "check full coverage", "commit": commits["T10"],
            })
            assert not completed.isError
            assert json.loads(completed.content[0].text)["verdict"] == "done"

    assert evidence_by_task(schema_dsn, target) == commits


async def test_completion_does_not_borrow_evidence_across_profile_revision_or_workflow(tmp_path, schema_dsn):
    sb = Sandbox(tmp_path)
    baseline = git(sb.dev, "rev-parse", "HEAD")
    spec = manifest(REQUIRED, baseline=baseline)
    approved = tmp_path / "approved.md"
    approved.write_text(spec, encoding="utf-8")
    commit = sb.commit({SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n", "TASKS.md": "- [x] T01\n"})

    async def completion(target, base, request_id, sha, **selection):
        async with mcp_session(base, token=target.agent) as client:
            result = await client.call_tool("report_and_wait", {
                "workflow_id": str(target.workflow), "request_id": request_id,
                "summary": "check completion", "commit": sha, **selection,
            })
            assert not result.isError, result.content
            return json.loads(result.content[0].text)

    with managed_server(schema_dsn, sb, manifest_path=str(approved), test_timeout_sec=30) as target:
        result = await completion(target, target.base, "original", commit, task_id="T01", manifest_revision=1)
        assert result["verdict"] == "done"
    assert evidence_by_task(schema_dsn, target) == {"T01": commit}

    gap = "Missing PASS evidence for: T01"
    profiles = json.loads(target.profile.read_text(encoding="utf-8"))
    profiles[0]["test_timeout_sec"] = 31
    target.profile.write_text(json.dumps(profiles), encoding="utf-8")
    with restart(schema_dsn, target) as (base, _):
        assert (await completion(target, base, "wrong-profile", commit))["assessment"] == gap

    profiles[0]["test_timeout_sec"] = 30
    target.profile.write_text(json.dumps(profiles), encoding="utf-8")
    revised = manifest(REQUIRED, revision=2, baseline=baseline)
    approved.write_text(revised, encoding="utf-8")
    candidate = sb.commit({SPEC: revised})
    with restart(schema_dsn, target) as (base, _):
        assert (await completion(target, base, "wrong-revision", candidate))["assessment"] == gap

    approved.write_text(spec, encoding="utf-8")
    with managed_server(schema_dsn, sb, manifest_path=str(approved), test_timeout_sec=30) as other:
        assert other.workflow != target.workflow
        assert (await completion(other, other.base, "wrong-scope", commit))["assessment"] == gap
        assert not evidence_by_task(schema_dsn, other)
