"""Apply the managed PostgreSQL schema in version order."""
from pathlib import Path

POSTGRES_MIGRATIONS = Path(__file__).resolve().parents[2] / "project" / "infrastructure" / "postgres_migrations"


def migrate_postgres(dsn: str, *, directory: Path = POSTGRES_MIGRATIONS) -> None:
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
