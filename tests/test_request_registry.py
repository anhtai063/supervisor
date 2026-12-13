from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest

from modules.workflow.infrastructure.managed_report_storage import ManagedReportConflict
from tests.support.workflow import runtime


def test_concurrent_registration_and_transition(runtime):
    store, scope = runtime.store, runtime.scope
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(lambda _: store.register(*scope, "id", "a" * 64), range(4)))
        assert all(record.state == "queued" for record in records)
        claims = list(pool.map(lambda _: store.claim(*scope, "id", uuid4()), range(4)))
    claim, = [item for item in claims if item]
    with pytest.raises(ManagedReportConflict):
        store.register(*scope, "id", "b" * 64)
    assert store.session_counters(*scope) == (1, None, 0)
    assert store.finalize(claim, {"verdict": "continue"})
    assert not store.finalize(claim, {"verdict": "done"})
    assert store.register(*scope, "id", "a" * 64).response == {"verdict": "continue"}


def test_queue_survives_restart_and_has_one_claim_per_workflow(runtime):
    store, scope = runtime.store, runtime.scope
    first = runtime.claim()
    store.register(*scope, "next", "a" * 64)
    assert store.claim(*scope, "next", uuid4()) is None
    assert store.reconcile_startup() == 1
    assert not store.interrupt(first)
    assert store.claim(*scope, "next", uuid4()).round_no == 2


def test_revoked_owner_cannot_finalize_or_modify_queue(runtime):
    store, scope = runtime.store, runtime.scope
    claim = runtime.claim()
    for stale in (replace(claim, owner=uuid4()), replace(claim, fence=claim.fence + 1)):
        assert not store.finalize(stale, {"verdict": "done"})
        assert not store.interrupt(stale)
        assert not store.claim_is_active(stale)
    assert store.claim_is_active(claim)
    store.set_stop(*scope, True)
    store.set_stop(*scope, False)
    assert not store.claim_is_active(claim)
    assert store.finalize(claim, {"verdict": "done"})
    assert store.status(*scope, "first").response["verdict"] == "blocked"


def test_registry_state_and_round_roll_back_together(runtime):
    claim = runtime.claim()
    with pytest.raises(TypeError):
        runtime.store.finalize(claim, {"verdict": "done", "invalid": object()})
    assert runtime.store.claim_is_active(claim)
    assert runtime.store.session_counters(*runtime.scope) == (1, None, 0)
