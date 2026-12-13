import time
from uuid import uuid4

import pytest

from tests.support.workflow import runtime


def publish(runtime, expires=60):
    claim = runtime.claim()
    review = {
        "decision_id": "decision", "context_digest": "d" * 64,
        "context": {"hard_rule": "next_task"}, "expires_ms": int((time.time() + expires) * 1000),
    }
    assert runtime.store.publish_verification(claim, {"status": "pass"}, review, 1)
    assert not runtime.store.publish_verification(claim, {}, review, 1)
    return claim, review


def test_queue_enqueue_and_result_are_idempotent(runtime):
    claim, review = publish(runtime)
    store, scope = runtime.store, runtime.scope
    assert store.pending_reviews(*scope) == [review]
    args = (*scope, "decision", "d" * 64)
    answer = {"submission_id": "first", "action": "continue"}
    assert store.submit_review(*args, answer)
    assert store.pending_reviews(*scope) == []
    assert store.review_action(claim) == "continue"
    assert store.finalize(claim, {"verdict": "continue"})
    assert store.submit_review(*args, answer)
    assert not store.submit_review(*args, dict(answer, action="blocked"))
    assert not store.submit_review(*args, dict(answer, submission_id="other"))


@pytest.mark.parametrize("decided", [False, True])
def test_startup_preserves_decided_and_never_requeues_pending(runtime, decided):
    publish(runtime)
    store, scope = runtime.store, runtime.scope
    args = (*scope, "decision", "d" * 64, {"submission_id": "one", "action": "continue"})
    if decided:
        assert store.submit_review(*args)
    assert store.reconcile_startup() == 1
    assert not store.pending_reviews(*scope)
    assert store.submit_review(*args) is decided


@pytest.mark.parametrize("invalid", ["workflow", "project", "digest", "expired", "generation", "action"])
def test_decision_requires_the_approved_scope_and_exact_context_digest(runtime, invalid):
    claim, _ = publish(runtime, -5 if invalid == "expired" else 60)
    store = runtime.store
    project, workflow = runtime.scope
    if invalid == "generation":
        store.set_stop(*runtime.scope, True)
        store.set_stop(*runtime.scope, False)
    assert not store.submit_review(
        uuid4() if invalid == "project" else project, uuid4() if invalid == "workflow" else workflow,
        "decision", ("0" if invalid == "digest" else "d") * 64,
        {"submission_id": "one", "action": "done" if invalid == "action" else "continue"},
    )
    assert store.review_action(claim) is None
