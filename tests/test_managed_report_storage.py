"""Integration tests against a disposable PostgreSQL database."""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest


from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres

def test_managed_report_registry_isolation_replay_and_fencing():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")

    from psycopg.errors import ForeignKeyViolation

    from modules.workflow.infrastructure.managed_report_storage import (
        ManagedReportConflict,
        ManagedReportRecord,
        ManagedReportStorage,
    )
    from modules.project.infrastructure.project_budget import ProjectBudget
    from modules.project.domain.registration import ProjectRegistration
    from modules.project.infrastructure.project_registry import ProjectRegistry

    registry = ProjectRegistry(dsn)
    migrate_postgres(dsn)
    store = ManagedReportStorage(dsn)
    workflow_id = uuid4()
    first, second = uuid4(), uuid4()
    for project in (first, second):
        registry.register(
            ProjectRegistration(project, f"managed-{project}", "Managed", "", "https://example.test/app", "main"),
            workflow_id,
        )

    first_scope, second_scope = (first, workflow_id), (second, workflow_id)
    unrelated_scope = (second, uuid4())
    digest = "a" * 64
    other_digest = "b" * 64
    assert store.status(*unrelated_scope, "report") is None
    with pytest.raises(ForeignKeyViolation):
        store.register(*unrelated_scope, "report", digest)
    assert store.register(*first_scope, "report", digest) == ManagedReportRecord("queued", None)
    assert store.status(*second_scope, "report") is None
    assert store.register(*second_scope, "report", other_digest).state == "queued"
    with pytest.raises(ManagedReportConflict):
        store.register(*first_scope, "report", other_digest)

    store.register(*first_scope, "another", digest)
    with ThreadPoolExecutor(max_workers=3) as workers:
        attempts = [
            workers.submit(store.claim, *first_scope, "report", uuid4()),
            workers.submit(store.claim, *first_scope, "another", uuid4()),
            workers.submit(store.claim, *second_scope, "report", uuid4()),
        ]
    first_results = [attempt.result() for attempt in attempts[:2]]
    first_claims = [claim for claim in first_results if claim is not None]
    assert len(first_claims) == 1
    first_claim = first_claims[0]
    second_claim = attempts[2].result()
    assert second_claim is not None
    assert not store.finalize(replace(first_claim, fence=first_claim.fence + 1), {"result": "stale fence"})
    assert not store.interrupt(replace(first_claim, owner=uuid4()))
    assert not store.interrupt(replace(second_claim, project_id=first))

    response = {"verdict": "continue"}
    assert store.finalize(second_claim, response)
    assert not store.finalize(second_claim, {"verdict": "done"})
    assert store.register(*second_scope, "report", other_digest) == ManagedReportRecord("finalized", response)
    assert store.reconcile_startup() == 1
    assert store.status(*first_scope, first_claim.request_id) == ManagedReportRecord("interrupted", None)
    assert not store.finalize(first_claim, response)
    assert store.claim(*first_scope, first_claim.request_id, uuid4()) is None

    queued_id = "another" if first_claim.request_id == "report" else "report"
    assert not store.set_stop(*unrelated_scope, True)
    assert store.set_stop(*first_scope, True)
    assert store.stop_active(*first_scope)
    assert not store.stop_active(*second_scope)
    assert store.claim(*first_scope, queued_id, uuid4()) is None
    assert store.set_stop(*first_scope, False)
    queued = store.claim(*first_scope, queued_id, uuid4())
    assert queued is not None
    assert store.claim_is_active(queued)
    assert store.set_stop(*first_scope, True)
    assert not store.claim_is_active(queued)
    assert store.set_stop(*first_scope, False)
    assert not store.claim_is_active(queued)
    assert store.finalize(queued, {"verdict": "done"})
    stopped = store.status(*first_scope, queued_id)
    assert stopped.state == "finalized"
    assert stopped.response["verdict"] == "blocked"
    assert store.register(*first_scope, queued_id, digest) == stopped
    assert store.status(*second_scope, "report") == ManagedReportRecord("finalized", response)

    budget = ProjectBudget(dsn)
    assert not budget.reserve(first, 0)
    with ThreadPoolExecutor(max_workers=6) as workers:
        reservations = list(workers.map(lambda _: budget.reserve(first, 2), range(6)))
    assert sum(reservations) == 2
    assert not budget.reserve(first, 2)
    assert budget.reserve(first, None)
    assert not budget.reserve(first, 3)
    assert budget.reserve(second, 1)
    assert not budget.reserve(second, 1)
