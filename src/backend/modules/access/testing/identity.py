"""Build an authenticated agent identity without issuing a live credential."""
from uuid import UUID

from modules.access.domain.identity import ManagedPrincipal


def agent_principal(project_id: UUID, digest: bytes) -> ManagedPrincipal:
    return ManagedPrincipal("agent", project_id, digest)
