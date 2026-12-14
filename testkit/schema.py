"""Module tests prepare the same SQL resources without loading Bootstrap.

The Bootstrap test compares the runner body and resource location with
production. System tests continue to exercise the production entry point.
"""
from pathlib import Path


def postgres_migrations() -> Path:
    return Path(__file__).resolve().parents[1] / "src/backend/modules/project/infrastructure/postgres_migrations"


def migrate_postgres(dsn: str, *, directory: Path = postgres_migrations()) -> None:
    import psycopg

    migrations = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    with psycopg.connect(dsn) as db:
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
