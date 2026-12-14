"""In-memory read side of the project directory for scope tests."""

from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID

from modules.access.api.identity import ManagedPrincipal
from modules.project.domain.registration import ProjectRegistration, ReviewBranch


@dataclass
class MemoryProjectDirectory:
    workflows: dict[tuple[UUID, UUID], ProjectRegistration] = field(default_factory=dict)
    grants: dict[bytes, ManagedPrincipal] = field(default_factory=dict)
    limits: dict[bytes, UUID] = field(default_factory=dict)
    branches: dict[UUID, ReviewBranch] = field(default_factory=dict)

    def authenticate(self, token: bytes) -> ManagedPrincipal | None:
        return self.grants.get(sha256(token).digest())

    def resolve_workflow(self, principal: ManagedPrincipal, workflow_id: UUID) -> ProjectRegistration | None:
        digest = principal.token_digest
        if self.grants.get(digest) != principal:
            return None
        if digest in self.limits and self.limits[digest] != workflow_id:
            return None
        return self.workflows.get((principal.project_id, workflow_id))

    def get_review_branch(self, project_id: UUID) -> ReviewBranch | None:
        return self.branches.get(project_id)
