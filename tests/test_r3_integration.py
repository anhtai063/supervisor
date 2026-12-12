import json
from contextlib import closing
from dataclasses import replace

from modules.legacy.engine import Engine
from modules.legacy.storage import Storage, connect
from tests.conftest import start_server
from tests.support.mcp import mcp_session
from tests.test_task_commit import MARKERS, SPEC, pilot
from tests.test_task_manifest import REQUIRED, manifest


async def test_pilot_gdc_001_requires_the_original_t07_completion_commit(pilot):
    sb, cfg, _, baseline, _ = pilot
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

    store = Storage(cfg.data_dir)
    store.approve_manifest(1, spec)

    def scoped(task, *, sha=None, rev=1, request_id=None):
        return {"request_id": request_id or task, "summary": "complete", "commit": sha or commits[task],
                "task_id": task, "manifest_revision": rev, "test_output": "client says pass"}

    with start_server(replace(cfg, coverage_mode="enforce", max_rounds=20)) as (base, _):
        async with mcp_session(base + "/v2") as session:
            for task in tasks:
                if task == "T07":
                    continue
                reported = await session.call_tool("report_and_wait", scoped(task))
                assert not reported.isError, reported.content
            gap = json.loads(reported.content[0].text)
            assert gap["verdict"] == "continue"
            assert gap["assessment"] == "Missing PASS evidence for: T07"
            assert len(store.recent(limit=-1)) == 9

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
            assert len(store.recent(limit=-1)) == 9

            recovered = await session.call_tool("report_and_wait", scoped("T07"))
            assert not recovered.isError
            completed = await session.call_tool("report_and_wait", {
                "request_id": "completion", "summary": "check full coverage", "commit": commits["T10"],
            })
            assert not completed.isError
            assert json.loads(completed.content[0].text)["verdict"] == "done"

    with closing(connect(store.path, "ro")) as db:
        evidence = dict(db.execute("SELECT task_id, commit_oid FROM coverage_evidence"))
    assert evidence == commits
    assert len(store.recent(limit=-1)) == 11


async def test_completion_does_not_borrow_evidence_across_profile_revision_or_workflow(pilot):
    sb, cfg, _, baseline, _ = pilot
    cfg = replace(cfg, coverage_mode="enforce")
    engine = Engine(cfg)
    spec = manifest(REQUIRED, baseline=baseline)
    engine.storage.approve_manifest(1, spec)
    commit = sb.commit({SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n", "TASKS.md": "- [x] T01\n"})
    result = await engine.report_and_wait_v2("original", "complete", commit, task_id="T01", manifest_revision=1)
    assert json.loads(result)["verdict"] == "done"

    different_profile = Engine(replace(cfg, test_timeout_sec=cfg.test_timeout_sec + 1))
    wrong_profile = await different_profile.report_and_wait_v2("wrong-profile", "check completion", commit)
    assert json.loads(wrong_profile)["assessment"] == "Missing PASS evidence for: T01"

    revised = manifest(REQUIRED, revision=2, baseline=baseline)
    engine.storage.approve_manifest(1, revised)
    candidate = sb.commit({SPEC: revised})
    with closing(connect(engine.storage.path)) as db:
        db.execute("INSERT INTO workflows VALUES (2, 1, 'different-run')")
    engine.storage.approve_manifest(2, revised)
    with closing(connect(engine.storage.path)) as db:
        db.execute("INSERT INTO sessions VALUES (2, 1, 1, NULL, 0, 0, 1)")
        db.execute("INSERT INTO rounds (workflow_id, session_no, round_no, verdict, history_json, origin) "
                   "VALUES (2, 1, 1, 'done', '{}', 'live')")
        db.execute(
            "INSERT INTO coverage_evidence VALUES (2, 2, 'T01', 1, ?, ?, 1, 1, '2026-12-06T00:00:00+00:00')",
            (commit, engine.verifier.coverage_profile()),
        )
    wrong_scope = await engine.report_and_wait_v2("wrong-scope", "check completion", candidate)
    assert json.loads(wrong_scope)["assessment"] == "Missing PASS evidence for: T01"
    assert engine.storage.evidence_commits(1, 2, engine.verifier.coverage_profile()) == []
