"""Keep test schema preparation aligned with the managed migration runner."""
import ast
import inspect

from modules.bootstrap.infrastructure import postgres_migrations as production
from testkit import schema


def test_isolated_schema_matches_managed_migrations():
    def body(fn):
        return [ast.dump(node) for node in ast.parse(inspect.getsource(fn)).body[0].body]

    assert schema.postgres_migrations().is_dir()
    assert schema.postgres_migrations() == production.POSTGRES_MIGRATIONS
    assert body(schema.migrate_postgres) == body(production.migrate_postgres)
