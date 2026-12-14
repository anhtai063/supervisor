"""Runtime advisory can only choose bounded actions on verified facts."""
import asyncio
import json

import pytest

from modules.policy.api.verify_result import VerifyResult
from modules.workflow.testing.runtime import SHA
from tests.support.workflow import runtime


@pytest.mark.parametrize("action,accepted,verdict", [
    ("continue", True, "continue"), ("blocked", True, "blocked"),
    ("permission_change", True, "blocked"), ("security_exception", True, "blocked"),
    ("done", False, "continue"), ("advance_phase", False, "continue"),
    ("request_fix", False, "continue"),
])
async def test_advisory_preserves_verifier_and_hard_rules(runtime, action, accepted, verdict):
    ops = runtime.operations(budget_limit=1, review_timeout=3)
    report = asyncio.create_task(runtime.report(ops, "review", summary="PRIVATE", output="PRIVATE"))
    try:
        async with asyncio.timeout(3):
            while not (rows := runtime.store.pending_reviews(*runtime.scope)):
                await asyncio.sleep(0.02)
        review, = rows
        assert "PRIVATE" not in json.dumps(review)
        assert review["context"]["hard_rule"] == "next_task"
        result = runtime.store.submit_review(
            *runtime.scope, review["decision_id"], review["context_digest"],
            {"submission_id": "one", "action": action},
        )
        assert result is accepted
    finally:
        reply = await report
    assert reply["verdict"] == verdict
    runtime.verifier.verify.assert_called_once_with(SHA)


async def test_single_selected_provider_timeout_keeps_hard_rule(runtime):
    runtime.verifier.verify.return_value = VerifyResult("fail", "test", 1, resolved_commit=SHA)
    reply = await runtime.report(runtime.operations(budget_limit=1), "timeout")
    assert reply["verdict"] == "continue" and "phase=test" in reply["next_instruction"]
    assert not runtime.store.pending_reviews(*runtime.scope)
