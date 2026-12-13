"""Resolve authenticated workflow scope from the project directory."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from modules.access.domain.identity import ManagedPrincipal
from modules.project.domain.registration import ProjectRegistration, ReviewBranch


@dataclass(frozen=True, slots=True)
class ProjectWorkflow:
    project: ProjectRegistration
    workflow_id: UUID


class ProjectDirectory(Protocol):
    def authenticate(self, token: bytes) -> ManagedPrincipal | None: ...

    def resolve_workflow(self, principal: ManagedPrincipal, workflow_id: UUID) -> ProjectRegistration | None: ...

    def get_review_branch(self, project_id: UUID) -> ReviewBranch | None: ...


class ProjectScope:
    def __init__(self, registry: ProjectDirectory):
        self._registry = registry

    def authenticate(self, token: bytes) -> ManagedPrincipal | None:
        return self._registry.authenticate(token)

    async def resolve(self, principal: ManagedPrincipal, workflow_id: UUID, role: str) -> ProjectWorkflow:
        if principal.role != role:
            raise ValueError("workflow is unavailable")
        project = await asyncio.to_thread(self._registry.resolve_workflow, principal, workflow_id)
        if project is None:
            raise ValueError("workflow is unavailable")
        return ProjectWorkflow(project, workflow_id)

    async def get_review_branch(self, project_id: UUID) -> ReviewBranch | None:
        return await asyncio.to_thread(self._registry.get_review_branch, project_id)
