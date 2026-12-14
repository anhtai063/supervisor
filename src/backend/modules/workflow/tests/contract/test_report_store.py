from uuid import uuid4

import pytest

from modules.workflow.api.report import ManagedReportConflict, ManagedReportRecord, STOP_RESPONSE


@pytest.fixture
def scope(context):
    return context.project.id, context.workflow_id


class ReportStoreContract:
    def test_register_and_lookup_are_scoped_and_replay_is_immutable(self, store, scope):
        digest = "a" * 64
        assert store.status(*scope, "id") is None
        queued = store.register(*scope, "id", digest)
        assert queued == ManagedReportRecord("queued", None)
        assert store.register(*scope, "id", digest) == queued
        assert store.status(scope[0], uuid4(), "id") is None
        assert store.imported_replay(*scope, "id", bytes.fromhex(digest)) is None
        with pytest.raises(ManagedReportConflict):
            store.register(*scope, "id", "b" * 64, old_digest=bytes.fromhex(digest))
        assert store.status(*scope, "id") == queued

    def test_stop_rejects_queued_report_permanently_without_claiming(self, store, scope):
        store.register(*scope, "id", "a" * 64)
        assert store.reject_for_stop(*scope, "id") is None
        assert store.set_stop(*scope, True)
        assert store.claim(*scope, "id", uuid4()) is None
        blocked = store.reject_for_stop(*scope, "id")
        assert blocked == ManagedReportRecord("finalized", STOP_RESPONSE)
        assert store.session_counters(*scope) == (0, None, 0)
        assert store.set_stop(*scope, False)
        assert store.register(*scope, "id", "a" * 64) == blocked
        assert store.claim(*scope, "id", uuid4()) is None

    def test_one_claim_advances_exactly_one_round(self, store, scope):
        store.register(*scope, "first", "a" * 64)
        store.register(*scope, "second", "b" * 64)
        owner = uuid4()
        claim = store.claim(*scope, "first", owner)
        assert (claim.owner, claim.round_no, claim.fence) == (owner, 1, 1)
        assert store.status(*scope, "first") == ManagedReportRecord("running", None)
        assert store.claim(*scope, "second", uuid4()) is None
        assert store.session_counters(*scope) == (1, None, 0)


class TestMemoryReportStore(ReportStoreContract):
    @pytest.fixture
    def store(self, memory_store):
        return memory_store


@pytest.mark.postgres
class TestPostgresReportStore(ReportStoreContract):
    @pytest.fixture
    def store(self, postgres_store):
        return postgres_store
