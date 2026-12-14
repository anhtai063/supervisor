"""Workflow test driver with deterministic verification at the application boundary."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import Mock
from uuid import uuid4

if TYPE_CHECKING:
    from modules.project.api.scope import ProjectWorkflow
    from modules.workflow.testing.storage import ManagedReportStorage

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
        from modules.workflow.testing.operations import ManagedWorkflowOperations, WorkflowExecution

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
