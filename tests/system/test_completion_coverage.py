import pytest

from modules.policy.api.manifest import TaskManifest, WorkflowTask
from modules.workflow.testing.runtime import SHA
from tests.support.workflow import runtime


@pytest.mark.parametrize("lineage", [True, False])
async def test_required_markers_need_verified_commits_on_current_lineage(runtime, lineage):
    tasks = tuple(WorkflowTask(name, 1, True, name) for name in ("T01", "T02"))
    manifest = TaskManifest(1, "0" * 40, tasks)
    verifier = runtime.verifier
    verifier.verify.return_value.tasks_md = "- [x] Done"
    verifier.validate_task_commit.side_effect = tasks
    verifier.coverage_snapshot.return_value = {("T01", 1), ("T02", 1)}
    verifier.marker_on_lineage.side_effect = lambda old, new, marker: lineage or old == new
    ops = runtime.operations(manifest=manifest)
    first = await runtime.report(ops, "first", task="T01")
    assert first["verdict"] == "continue" and "T02" in first["assessment"]
    second = "b" * 40
    verifier.verify.return_value.resolved_commit = second
    final = await runtime.report(ops, "second", task="T02", commit=second)
    assert final["verdict"] == ("done" if lineage else "continue")
    verifier.marker_on_lineage.assert_any_call(SHA, second, ("T01", 1))


async def test_stop_and_round_limit_precede_coverage(runtime):
    ops = runtime.operations(max_rounds=1)
    await runtime.report(ops, "initial")
    assert (await runtime.report(ops, "limit", task="T01"))["verdict"] == "blocked"
    runtime.store.set_stop(*runtime.scope, True)
    assert (await runtime.report(ops, "stop", task="T01"))["verdict"] == "blocked"
    runtime.verifier.validate_task_commit.assert_not_called()
    runtime.verifier.coverage_snapshot.assert_not_called()


async def test_no_manifest_cannot_complete_and_replay_preserves_verdict(runtime):
    runtime.verifier.verify.return_value.tasks_md = ""
    reply = await runtime.report(runtime.operations(), "missing")
    assert reply["verdict"] == "blocked"
    assert await runtime.report(runtime.operations(), "missing") == reply
    runtime.verifier.verify.assert_called_once()
