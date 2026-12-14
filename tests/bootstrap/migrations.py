"""Production schema and migration runner for integration scenarios."""

from modules.bootstrap.infrastructure.postgres_migrations import POSTGRES_MIGRATIONS, migrate_postgres

__all__ = ["POSTGRES_MIGRATIONS", "migrate_postgres"]
