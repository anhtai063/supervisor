"""PostgreSQL registry for managed projects."""
from __future__ import annotations

from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

import psycopg

from modules.access.domain.identity import ManagedPrincipal, credential_digest
from modules.project.domain import registration
from modules.project.infrastructure.workflow_queries import read_stop


class ProjectRegistry:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def register(self, project: registration.ProjectRegistration, workflow_id: UUID) -> None:
        """Create a project and its first workflow atomically."""
        with psycopg.connect(self._dsn) as db:
            db.execute(
                "INSERT INTO projects (id, project_key, name, description, git_remote, git_branch) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (project.id, project.key, project.name, project.description, project.git_remote, project.git_branch),
            )
            db.execute(
                "INSERT INTO project_workflows (project_id, id) VALUES (%s, %s)",
                (project.id, workflow_id),
            )

    def get_workflow(self, project_id: UUID, workflow_id: UUID) -> registration.ProjectRegistration | None:
        """Trusted operator lookup; never expose this as an agent authorization check."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT p.id, p.project_key, p.name, p.description, p.git_remote, p.git_branch "
                "FROM projects p JOIN project_workflows w ON w.project_id = p.id "
                "WHERE p.id = %s AND w.id = %s", (project_id, workflow_id),
            ).fetchone()
        return registration.ProjectRegistration(*row) if row else None

    def resolve_agent_workflow(self, token: str, workflow_id: UUID) -> registration.ProjectRegistration | None:
        """Resolve configuration using only the project granted by a valid agent token."""
        principal = self.authenticate(token.encode())
        if principal is None or principal.role != "agent":
            return None
        return self.resolve_workflow(principal, workflow_id)

    def authenticate(self, token: bytes) -> ManagedPrincipal | None:
        digest = sha256(token).digest()
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT role, project_id FROM project_tokens WHERE digest = %s AND revoked_at IS NULL",
                (digest,),
            ).fetchone()
        return ManagedPrincipal(*row, digest) if row else None

    def resolve_workflow(self, principal: ManagedPrincipal, workflow_id: UUID) -> registration.ProjectRegistration | None:
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT p.id, p.project_key, p.name, p.description, p.git_remote, p.git_branch "
                "FROM projects p JOIN project_workflows w ON w.project_id = p.id "
                "JOIN project_tokens t ON t.project_id = p.id "
                "AND (t.connector_workflow_id IS NULL OR t.connector_workflow_id = w.id) "
                "WHERE t.digest = %s AND t.revoked_at IS NULL AND t.role = %s "
                "AND p.id = %s AND w.id = %s",
                (principal.token_digest, principal.role, principal.project_id, workflow_id),
            ).fetchone()
        return registration.ProjectRegistration(*row) if row else None

    def get_review_branch(self, project_id: UUID) -> registration.ReviewBranch | None:
        """Read review policy for an already authorized project."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT review_branch, review_branch_revision FROM project_release_branches WHERE project_id = %s",
                (project_id,),
            ).fetchone()
        return registration.ReviewBranch(*row) if row else None

    def get_release_policy(self, project_id: UUID) -> registration.ReleasePolicy | None:
        """Read both targets and the revision that fences automatic merges."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT review_branch, main_branch, release_mode, auto_merge, release_policy_revision "
                "FROM project_release_branches WHERE project_id = %s", (project_id,),
            ).fetchone()
        return registration.ReleasePolicy(*row) if row else None

    def workflow_stopped(self, project_id: UUID, workflow_id: UUID) -> bool:
        """An absent or out-of-scope workflow cannot authorize work."""
        with psycopg.connect(self._dsn) as db:
            row = read_stop(db, project_id, workflow_id)
        return row is None or row[0] is not False

    def issue_agent_token(self, project_id: UUID) -> str:
        """Issue a token after the caller has authorized project administration."""
        return self._issue_token(project_id, "agent")

    def issue_reviewer_token(self, project_id: UUID) -> str:
        """Issue a project-scoped advisory reviewer credential."""
        return self._issue_token(project_id, "reviewer")

    def _issue_token(self, project_id: UUID, role: str) -> str:
        token = token_urlsafe(32)
        with psycopg.connect(self._dsn) as db:
            db.execute(
                "INSERT INTO project_tokens (digest, project_id, role) VALUES (%s, %s, %s)",
                (credential_digest(token), project_id, role),
            )
        return token

    def revoke_agent_token(self, project_id: UUID, token: str) -> bool:
        with psycopg.connect(self._dsn) as db:
            result = db.execute(
                "UPDATE project_tokens SET revoked_at = now() "
                "WHERE project_id = %s AND digest = %s AND role = 'agent' AND revoked_at IS NULL",
                (project_id, credential_digest(token)),
            )
        return result.rowcount == 1
