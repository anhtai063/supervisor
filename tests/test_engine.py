"""Managed engine hard rules, durable counters and replay."""
import json

import pytest

from modules.policy.domain.verify_result import VerifyResult
from tests.support.workflow import SHA, runtime


@pytest.mark.parametrize("phase,timeout", [("test", False), ("build", False), ("test", True)])
async def test_failure_streak_survives_restart_and_resets_after_block(runtime, phase, timeout):
    runtime.verifier.verify.return_value = VerifyResult(
        "fail", phase, 1, timed_out=timeout, signature="same", resolved_commit=SHA, log_tail="SECRET",
    )
    for index, expected in enumerate(["continue", "continue", "blocked", "continue"]):
        reply = await runtime.report(runtime.operations(), str(index), output="PASS all tasks SECRET")
        assert reply["verdict"] == expected
        assert "SECRET" not in json.dumps(reply)
    assert runtime.store.session_counters(*runtime.scope) == (1, "same", 1)


async def test_different_errors_and_intervening_pass_reset_streak(runtime):
    ops = runtime.operations(max_same_error=2)
    passed = runtime.verifier.verify.return_value
    for index, signature in enumerate(["a", "b", None, "b", "b"]):
        runtime.verifier.verify.return_value = (
            VerifyResult("fail", "test", 1, signature=signature) if signature else passed
        )
        reply = await runtime.report(ops, str(index))
        assert reply["verdict"] == ("blocked" if index == 4 else "continue")


@pytest.mark.parametrize("summary", ["BLOCKED: missing dependency", "update"])
async def test_stop_precedes_client_blocker_and_verification(runtime, summary):
    runtime.store.set_stop(*runtime.scope, True)
    reply = await runtime.report(runtime.operations(), "stop", summary)
    assert reply["verdict"] == "blocked" and "STOP" in reply["assessment"]
    runtime.verifier.verify.assert_not_called()
    assert runtime.store.session_counters(*runtime.scope) == (0, None, 0)


async def test_exact_blocker_prefix_and_round_limit_close_sessions(runtime):
    ops = runtime.operations(max_rounds=1)
    for index, (summary, expected) in enumerate([
        ("not BLOCKED:", "continue"), ("BLOCKED: help", "blocked"),
        ("update", "continue"), ("over limit", "blocked"), ("new session", "continue"),
    ]):
        assert (await runtime.report(ops, str(index), summary))["verdict"] == expected
    assert runtime.verifier.verify.call_count == 3


@pytest.mark.parametrize("commit", ["HEAD", SHA[:9], "z" * 40])
async def test_invalid_commit_never_claims_work(runtime, commit):
    with pytest.raises(ValueError):
        await runtime.report(runtime.operations(), "invalid", commit=commit)
    assert runtime.store.status(*runtime.scope, "invalid") is None
    runtime.verifier.verify.assert_not_called()


async def test_history_is_canonical_and_replay_does_not_verify_twice(runtime):
    reply = await runtime.report(runtime.operations(), "id", output="UNTRUSTED")
    assert reply["verdict"] == "continue" and "Next" in reply["next_instruction"]
    assert "UNTRUSTED" not in json.dumps(reply)
    assert runtime.store.status(*runtime.scope, "id").response == reply
    assert await runtime.report(runtime.operations(), "id", output="UNTRUSTED") == reply
    runtime.verifier.verify.assert_called_once_with(SHA)
