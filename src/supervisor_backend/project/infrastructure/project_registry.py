"""PostgreSQL registry for managed projects."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

import psycopg

from supervisor_backend.access.interface.auth import ManagedPrincipal


@dataclass(frozen=True, slots=True)
class ProjectRegistration:
    id: UUID
    key: str
    name: str
    description: str
    git_remote: str
    git_branch: str


@dataclass(frozen=True, slots=True)
class ReviewBranch:
    name: str
    revision: int


class ProjectRegistry:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def migrate(self) -> None:
        migrations = sorted(Path(__file__).with_name("postgres_migrations").glob("[0-9][0-9][0-9]_*.sql"))
        with psycopg.connect(self._dsn) as db:
            db.execute("SELECT pg_advisory_xact_lock(%s)", (1733795846,))
            db.execute("""
                CREATE TABLE IF NOT EXISTS supervisor_schema_migrations (
                    version integer PRIMARY KEY
                )
            """)
            applied = {version for version, in db.execute("SELECT version FROM supervisor_schema_migrations")}
            for migration in migrations:
                version = int(migration.name.split("_", 1)[0])
                if version not in applied:
                    db.execute(migration.read_text(encoding="utf-8"))
                    db.execute("INSERT INTO supervisor_schema_migrations VALUES (%s)", (version,))

    def register(self, project: ProjectRegistration, workflow_id: UUID) -> None:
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

    def get_workflow(self, project_id: UUID, workflow_id: UUID) -> ProjectRegistration | None:
        """Trusted operator lookup; never expose this as an agent authorization check."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT p.id, p.project_key, p.name, p.description, p.git_remote, p.git_branch "
                "FROM projects p JOIN project_workflows w ON w.project_id = p.id "
                "WHERE p.id = %s AND w.id = %s", (project_id, workflow_id),
            ).fetchone()
        return ProjectRegistration(*row) if row else None

    def resolve_agent_workflow(self, token: str, workflow_id: UUID) -> ProjectRegistration | None:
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

    def resolve_workflow(self, principal: ManagedPrincipal, workflow_id: UUID) -> ProjectRegistration | None:
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT p.id, p.project_key, p.name, p.description, p.git_remote, p.git_branch "
                "FROM projects p JOIN project_workflows w ON w.project_id = p.id "
                "JOIN project_tokens t ON t.project_id = p.id "
                "WHERE t.digest = %s AND t.revoked_at IS NULL AND t.role = %s "
                "AND p.id = %s AND w.id = %s",
                (principal.token_digest, principal.role, principal.project_id, workflow_id),
            ).fetchone()
        return ProjectRegistration(*row) if row else None

    def get_review_branch(self, project_id: UUID) -> ReviewBranch | None:
        """Read review policy for an already authorized project."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT review_branch, review_branch_revision FROM project_release_branches WHERE project_id = %s",
                (project_id,),
            ).fetchone()
        return ReviewBranch(*row) if row else None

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
                (sha256(token.encode()).digest(), project_id, role),
            )
        return token

    def revoke_agent_token(self, project_id: UUID, token: str) -> bool:
        with psycopg.connect(self._dsn) as db:
            result = db.execute(
                "UPDATE project_tokens SET revoked_at = now() "
                "WHERE project_id = %s AND digest = %s AND role = 'agent' AND revoked_at IS NULL",
                (project_id, sha256(token.encode()).digest()),
            )
        return result.rowcount == 1
