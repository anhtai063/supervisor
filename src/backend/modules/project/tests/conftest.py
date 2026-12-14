from dataclasses import dataclass
from hashlib import sha256
from typing import Callable
from uuid import UUID, uuid4

import pytest

from modules.access.testing.identity import agent_principal
from modules.project.application.project_routing import ProjectDirectory
from modules.project.domain.registration import ProjectRegistration, ReviewBranch
from modules.project.tests.fakes import MemoryProjectDirectory


@dataclass
class DirectoryCase:
    directory: ProjectDirectory
    project: ProjectRegistration
    workflow: UUID
    sibling: UUID
    token: bytes
    revoke: Callable[[], None]


@pytest.fixture
def project():
    return ProjectRegistration(uuid4(), "scope", "Scope", "", "https://example.test/repo", "main")


@pytest.fixture
def memory_directory(project):
    workflow, sibling = uuid4(), uuid4()
    token = b"fixture-only"
    digest = sha256(token).digest()
    directory = MemoryProjectDirectory(
        workflows={(project.id, key): project for key in (workflow, sibling)},
        grants={digest: agent_principal(project.id, digest)},
        limits={digest: workflow},
        branches={project.id: ReviewBranch("review", 2)},
    )

    def revoke():
        del directory.grants[digest]

    return DirectoryCase(directory, project, workflow, sibling, token, revoke)


@pytest.fixture
def postgres_directory(project, migrated_schema_dsn):
    import psycopg

    from modules.project.infrastructure.project_registry import ProjectRegistry

    workflow, sibling = uuid4(), uuid4()
    directory = ProjectRegistry(migrated_schema_dsn)
    directory.register(project, workflow)
    token = directory.issue_agent_token(project.id)
    with psycopg.connect(migrated_schema_dsn) as db:
        db.execute("INSERT INTO project_workflows (project_id, id) VALUES (%s, %s)", (project.id, sibling))
        db.execute(
            "UPDATE project_tokens SET connector_name = 'fixture', credential_id = %s, "
            "connector_workflow_id = %s WHERE digest = %s",
            (uuid4(), workflow, sha256(token.encode()).digest()),
        )
        db.execute(
            "INSERT INTO project_release_branches (project_id, review_branch, main_branch, review_branch_revision) "
            "VALUES (%s, 'review', 'main', 2)", (project.id,),
        )

    def revoke():
        assert directory.revoke_agent_token(project.id, token)

    return DirectoryCase(directory, project, workflow, sibling, token.encode(), revoke)
