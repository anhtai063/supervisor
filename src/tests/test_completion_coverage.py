import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from engine import Engine
from tests.test_storage import commit_round
from tests.test_task_commit import MARKERS, SPEC, pilot
from tests.test_task_manifest import OPTIONAL, REQUIRED, manifest


async def test_completion_requires_each_required_task_and_counts_current_round(pilot):
    sb, cfg, verifier, baseline, _ = pilot
    engine = Engine(replace(cfg, coverage_mode="enforce"), verifier)
    spec = manifest(REQUIRED, OPTIONAL.replace("[optional]", "[required]"), baseline=baseline)
    engine.storage.approve_manifest(1, spec)
    candidate = sb.commit({
        SPEC: spec, MARKERS: "# Task Completions\n- T01@1\n", "TASKS.md": "- [x] All checked\n",
    })
    first = json.loads(await engine.report_and_wait_v2(
        "first", "done", candidate, task_id="T01", manifest_revision=1,
    ))
    assert first["verdict"] == "continue"
    assert first["assessment"] == "Missing PASS evidence for: T02"
    assert engine.storage.recent()[-1]["rule"] == "coverage_gap"

    final = sb.commit({MARKERS: "# Task Completions\n- T01@1\n- T02@1\n"})
    second = json.loads(await engine.report_and_wait_v2(
        "second", "done", final, task_id="T02", manifest_revision=1,
    ))
    assert second["verdict"] == "done"
    assert len(engine.storage.evidence_commits(1, 1, verifier.coverage_profile())) == 2


@pytest.mark.parametrize("stop", [True, False])
async def test_stop_and_round_limit_precede_coverage(tmp_path, stop):
    from config import Config

    verifier = Mock()
    engine = Engine(Config(token="token", repo_path=str(tmp_path), data_dir=str(tmp_path),
                           coverage_mode="enforce", max_rounds=1), verifier)
    commit_round(engine.storage)
    if stop:
        Path(tmp_path, "STOP").touch()
    result = json.loads(await engine.report_and_wait_v2(
        "limit", "done", "a" * 40, task_id="T01", manifest_revision=1,
    ))
    assert result["verdict"] == "blocked"
    assert engine.storage.recent()[-1]["rule"] == ("stop" if stop else "max_rounds")
    verifier.verify.assert_not_called()
