"""Load the production migration runner only when a PostgreSQL test needs it."""
from pathlib import Path


def postgres_migrations() -> Path:
    from tests.bootstrap.migrations import POSTGRES_MIGRATIONS

    return POSTGRES_MIGRATIONS


def migrate_postgres(dsn: str, *, directory: Path | None = None) -> None:
    from tests.bootstrap.migrations import migrate_postgres as migrate

    if directory is None:
        migrate(dsn)
    else:
        migrate(dsn, directory=directory)
