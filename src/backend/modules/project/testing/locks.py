"""Integration test bindings for project locks."""

from modules.project.infrastructure.management_queries import lock_project
from modules.project.infrastructure.onboarding_queries import lock_credential_digest
from modules.project.infrastructure.workflow_queries import lock_merge_authority

__all__ = ['lock_credential_digest', 'lock_merge_authority', 'lock_project']
