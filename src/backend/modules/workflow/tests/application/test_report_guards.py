"""Exercise report validation and STOP arbitration without PostgreSQL."""
import pytest

from modules.workflow.testing.runtime import SHA


@pytest.mark.parametrize("summary", ["BLOCKED: missing dependency", "update"])
async def test_stop_precedes_client_blocker_and_verification(runtime, summary):
    runtime.store.set_stop(*runtime.scope, True)
    reply = await runtime.report(runtime.operations(), "stop", summary)
    assert reply["verdict"] == "blocked" and "STOP" in reply["assessment"]
    runtime.verifier.verify.assert_not_called()
    assert runtime.store.session_counters(*runtime.scope) == (0, None, 0)


@pytest.mark.parametrize("commit", ["HEAD", SHA[:9], "z" * 40])
async def test_invalid_commit_never_claims_work(runtime, commit):
    with pytest.raises(ValueError):
        await runtime.report(runtime.operations(), "invalid", commit=commit)
    assert runtime.store.status(*runtime.scope, "invalid") is None
    runtime.verifier.verify.assert_not_called()
