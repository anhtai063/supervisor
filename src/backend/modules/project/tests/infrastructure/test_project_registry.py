"""Integration test against a disposable, empty PostgreSQL database."""
import os
from uuid import uuid4

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import POSTGRES_MIGRATIONS, migrate_postgres


def test_registry_resolves_packaged_migrations():
    migrations = POSTGRES_MIGRATIONS
    assert (migrations / "001_project_registry.sql").is_file()
    assert (migrations / "021_review_branch_revision.sql").is_file()

def test_registry_isolates_workflows_and_rolls_back_duplicate_projects():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")

    from psycopg.errors import NotNullViolation, UniqueViolation

    from modules.project.domain.registration import ProjectRegistration
    from modules.project.infrastructure.project_registry import ProjectRegistry

    registry = ProjectRegistry(dsn)
    migrate_postgres(dsn)
    migrate_postgres(dsn)
    first = ProjectRegistration(uuid4(), f"first-{uuid4()}", "First", "", "https://example.test/first", "main")
    second = ProjectRegistration(uuid4(), f"second-{uuid4()}", "Second", "", "https://example.test/second", "main")
    first_workflow, second_workflow = uuid4(), uuid4()
    registry.register(first, first_workflow)
    registry.register(second, second_workflow)

    token = registry.issue_agent_token(first.id)
    second_token = registry.issue_agent_token(second.id)
    assert registry.resolve_agent_workflow(token, first_workflow) == first
    assert registry.resolve_agent_workflow(second_token, second_workflow) == second
    assert registry.resolve_agent_workflow(token, second_workflow) is None
    assert registry.resolve_agent_workflow(second_token, first_workflow) is None
    assert registry.resolve_agent_workflow("unknown-token", first_workflow) is None
    assert not registry.revoke_agent_token(second.id, token)
    assert registry.resolve_agent_workflow(token, first_workflow) == first
    assert registry.revoke_agent_token(first.id, token)
    assert registry.resolve_agent_workflow(token, first_workflow) is None

    replacement = ProjectRegistration(uuid4(), first.key, "Duplicate", "", first.git_remote, first.git_branch)
    with pytest.raises(UniqueViolation):
        registry.register(replacement, second_workflow)
    assert registry.resolve_agent_workflow(second_token, second_workflow) == second

    third = ProjectRegistration(uuid4(), f"third-{uuid4()}", "Third", "", first.git_remote, first.git_branch)
    with pytest.raises(NotNullViolation):
        registry.register(third, None)
    third_workflow = uuid4()
    registry.register(third, third_workflow)
    assert registry.resolve_agent_workflow(registry.issue_agent_token(third.id), third_workflow) == third
