from dataclasses import replace
from hashlib import sha256
from uuid import uuid4

import pytest


class ProjectDirectoryContract:
    def test_workflow_scope_and_identity(self, case):
        directory = case.directory
        assert directory.authenticate(b"unknown") is None
        principal = directory.authenticate(case.token)
        assert principal is not None
        assert principal.role == "agent"
        assert principal.project_id == case.project.id
        assert principal.token_digest == sha256(case.token).digest()
        assert directory.resolve_workflow(principal, case.workflow) == case.project
        assert directory.resolve_workflow(principal, case.sibling) is None
        assert directory.resolve_workflow(replace(principal, role="reviewer"), case.workflow) is None
        assert directory.resolve_workflow(replace(principal, project_id=uuid4()), case.workflow) is None

    def test_revocation_invalidates_cached_principal(self, case):
        principal = case.directory.authenticate(case.token)
        assert principal is not None
        case.revoke()
        assert case.directory.authenticate(case.token) is None
        assert case.directory.resolve_workflow(principal, case.workflow) is None

    def test_branch_revision_is_project_scoped(self, case):
        branch = case.directory.get_review_branch(case.project.id)
        assert (branch.name, branch.revision) == ("review", 2)
        assert case.directory.get_review_branch(uuid4()) is None


class TestMemoryDirectory(ProjectDirectoryContract):
    @pytest.fixture
    def case(self, memory_directory):
        return memory_directory


@pytest.mark.postgres
class TestPostgresDirectory(ProjectDirectoryContract):
    @pytest.fixture
    def case(self, postgres_directory):
        return postgres_directory
