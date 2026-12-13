from pathlib import Path

from modules.ops.infrastructure import sqlite_schema


def test_sqlite_source_schema_resources_resolve():
    migrations = Path(sqlite_schema.__file__).with_name("migrations")
    assert (migrations / "001_r1.sql").is_file()
    assert (migrations / "010_decision_context.sql").is_file()
    assert len(list(migrations.glob("*.sql"))) == sqlite_schema.VERSION
