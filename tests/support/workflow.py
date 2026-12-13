"""PostgreSQL workflow fixture with deterministic verification at the application boundary."""
from dataclasses import dataclass
from unittest.mock import Mock
from uuid import uuid4

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.policy.domain.verify_result import VerifyResult
from modules.project.application.project_routing import ProjectWorkflow
from modules.project.domain.registration import ProjectRegistration
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.workflow.application.managed_workflow import ManagedWorkflowOperations, WorkflowExecution
from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage

SHA = "a" * 40


@dataclass
class Runtime:
    store: ManagedReportStorage
    context: ProjectWorkflow
    verifier: Mock

    @property
    def scope(self):
        return self.context.project.id, self.context.workflow_id

    def operations(self, **options):
        profile = dict(manifest=None, budget_limit=0, review_timeout=0.2)
        profile.update(options)
        execution = WorkflowExecution(self.verifier, **profile)
        return ManagedWorkflowOperations(self.store, {self.scope: execution})

    async def report(self, ops, key, summary="update", commit=SHA, output="", task=None):
        return await ops.report_and_wait(
            self.context, key, summary, commit, output,
            task_id=task, manifest_revision=1 if task else None,
        )

    def claim(self, key="first"):
        self.store.register(*self.scope, key, "0" * 64)
        claim = self.store.claim(*self.scope, key, uuid4())
        assert claim is not None
        return claim


@pytest.fixture
def runtime(schema_dsn):
    registry = ProjectRegistry(schema_dsn)
    migrate_postgres(schema_dsn)
    project = ProjectRegistration(uuid4(), "runtime", "Runtime", "", "https://example.org/repo.git", "main")
    workflow = uuid4()
    registry.register(project, workflow)
    verifier = Mock()
    verifier.verify.return_value = VerifyResult("pass", "test", 0, resolved_commit=SHA, tasks_md="- [ ] Next")
    verifier.managed_coverage_profile.return_value = "test-profile"
    return Runtime(ManagedReportStorage(schema_dsn), ProjectWorkflow(project, workflow), verifier)
