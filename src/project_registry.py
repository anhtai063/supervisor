"""PostgreSQL registry for managed projects."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

import psycopg


@dataclass(frozen=True, slots=True)
class ProjectRegistration:
    id: UUID
    key: str
    name: str
    description: str
    git_remote: str
    git_branch: str


class ProjectRegistry:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def migrate(self) -> None:
        migration = Path(__file__).with_name("postgres_migrations") / "001_project_registry.sql"
        with psycopg.connect(self._dsn) as db:
            db.execute("SELECT pg_advisory_xact_lock(%s)", (1733795846,))
            db.execute("""
                CREATE TABLE IF NOT EXISTS supervisor_schema_migrations (
                    version integer PRIMARY KEY
                )
            """)
            applied = db.execute(
                "SELECT 1 FROM supervisor_schema_migrations WHERE version = 1"
            ).fetchone()
            if applied is None:
                db.execute(migration.read_text(encoding="utf-8"))
                db.execute("INSERT INTO supervisor_schema_migrations VALUES (1)")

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

    def resolve_agent_workflow(self, token: str, workflow_id: UUID) -> ProjectRegistration | None:
        """Resolve configuration using only the project granted by a valid agent token."""
        with psycopg.connect(self._dsn) as db:
            row = db.execute(
                "SELECT p.id, p.project_key, p.name, p.description, p.git_remote, p.git_branch "
                "FROM projects p JOIN project_workflows w ON w.project_id = p.id "
                "JOIN project_agent_tokens t ON t.project_id = p.id "
                "WHERE t.digest = %s AND t.revoked_at IS NULL AND w.id = %s",
                (sha256(token.encode()).digest(), workflow_id),
            ).fetchone()
        return ProjectRegistration(*row) if row else None

    def issue_agent_token(self, project_id: UUID) -> str:
        """Issue a token after the caller has authorized project administration."""
        token = token_urlsafe(32)
        with psycopg.connect(self._dsn) as db:
            db.execute(
                "INSERT INTO project_agent_tokens (digest, project_id) VALUES (%s, %s)",
                (sha256(token.encode()).digest(), project_id),
            )
        return token

    def revoke_agent_token(self, project_id: UUID, token: str) -> bool:
        with psycopg.connect(self._dsn) as db:
            result = db.execute(
                "UPDATE project_agent_tokens SET revoked_at = now() "
                "WHERE project_id = %s AND digest = %s AND revoked_at IS NULL",
                (project_id, sha256(token.encode()).digest()),
            )
        return result.rowcount == 1
