from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from modules.legacy import storage
from modules.policy.domain.decision_context import DecisionContext
from modules.legacy.storage import Storage, StorageError


def test_queue_enqueue_and_result_are_idempotent(tmp_path):
    store = Storage(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda _: store.enqueue_decision(1, "key", "external_mcp", 10_000), range(4)))
    assert len(set(ids)) == 1
    decision = ids[0]
    with pytest.raises(StorageError, match="idempotency conflict"):
        store.enqueue_decision(1, "key", "internal_llm", 10_000)
    assert store.decision_status(2, decision) is None
    with pytest.raises(StorageError, match="unknown decision correlation"):
        store.submit_decision(1, decision, "external_api", "sub", "continue")
    store.submit_decision(1, decision, "external_mcp", "sub", "continue")
    store.submit_decision(1, decision, "external_mcp", "sub", "continue")
    with pytest.raises(StorageError, match="already settled"):
        store.submit_decision(1, decision, "external_mcp", "sub", "blocked")
    assert store.decision_status(1, decision)["action"] == "continue"


def test_startup_preserves_decided_and_never_requeues_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "_epoch_ms", lambda: 1_000)
    store = Storage(tmp_path)
    expired = store.enqueue_decision(1, "first", "external_mcp", 50)
    ambiguous = store.enqueue_decision(1, "second", "external_mcp", 500)
    accepted = store.enqueue_decision(1, "third", "external_mcp", 500)
    store.submit_decision(1, accepted, "external_mcp", "sub", "continue")
    monkeypatch.setattr(storage, "_epoch_ms", lambda: 1_050)
    with pytest.raises(StorageError, match="no longer pending"):
        store.submit_decision(1, expired, "external_mcp", "late", "continue")
    restarted = Storage(tmp_path)
    restarted.reconcile_startup()
    assert restarted.enqueue_decision(1, "first", "external_mcp", 50) == expired
    assert restarted.enqueue_decision(1, "second", "external_mcp", 500) == ambiguous
    assert [restarted.decision_status(1, item)["state"] for item in (expired, ambiguous, accepted)] == [
        "expired", "ambiguous", "decided",
    ]
    with pytest.raises(StorageError, match="no longer pending"):
        restarted.submit_decision(1, ambiguous, "external_mcp", "late", "continue")


def test_decision_requires_the_approved_scope_and_exact_context_digest(tmp_path):
    store = Storage(tmp_path)
    context = DecisionContext("approved", "a" * 40, "next_task", "pass", "test", 0, False, None)
    decision = store.enqueue_decision(1, "fixture", "external_mcp", 10_000, context=context)
    assert store.pending_decisions(1, "wrong") == []
    assert store.pending_decisions(1, "approved")[0]["context_digest"] == context.digest()
    with pytest.raises(StorageError, match="idempotency conflict"):
        store.enqueue_decision(1, "fixture", "external_mcp", 10_000,
                               context=replace(context, commit_sha="b" * 40))
    with pytest.raises(StorageError, match="unknown decision correlation"):
        store.submit_decision(1, decision, "external_mcp", "sub", "continue",
                              scope="wrong", context_digest=context.digest())
