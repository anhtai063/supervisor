"""Upgrade the released PostgreSQL schema without reusing migration identities."""

import psycopg

from modules.bootstrap.infrastructure.postgres_migrations import POSTGRES_MIGRATIONS, migrate_postgres
from tests.test_management_api import schema_dsn


def test_upgrade_from_released_schema_preserves_settings_and_creates_cutover_receipts(schema_dsn, tmp_path):
    for migration in POSTGRES_MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
        if int(migration.name.split("_", 1)[0]) <= 24:
            (tmp_path / migration.name).write_bytes(migration.read_bytes())
    migrate_postgres(schema_dsn, directory=tmp_path)

    provider = ("https://review.example.test", "strong", "cheap")
    with psycopg.connect(schema_dsn) as db:
        assert db.execute(
            "SELECT max(version), to_regclass('sqlite_cutovers') FROM supervisor_schema_migrations"
        ).fetchone() == (24, None)
        assert db.execute(
            "SELECT to_regclass('portal_automatic_activation')::text, "
            "to_regclass('pending_review_submissions')::text"
        ).fetchone() == ("portal_automatic_activation", "pending_review_submissions")
        db.execute(
            "INSERT INTO reviewer_provider (base_url, strong_model, cheap_model) VALUES (%s, %s, %s)",
            provider,
        )

    migrate_postgres(schema_dsn)
    migrate_postgres(schema_dsn)

    with psycopg.connect(schema_dsn) as db:
        assert db.execute(
            "SELECT version FROM supervisor_schema_migrations ORDER BY version"
        ).fetchall() == [(version,) for version in range(1, 28)]
        assert db.execute("SELECT count(*) FROM connector_device_requests").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM sqlite_cutovers").fetchone() == (0,)
        assert db.execute(
            "SELECT base_url, strong_model, cheap_model FROM reviewer_provider"
        ).fetchone() == provider
        assert db.execute("SELECT sqlite_replay FROM managed_report_requests").fetchall() == []
