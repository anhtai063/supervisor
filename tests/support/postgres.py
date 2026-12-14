import os
from uuid import uuid4

import pytest


def _base_dsn():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required for real PostgreSQL verification")
    return dsn


@pytest.fixture
def schema_dsn():
    base = _base_dsn()
    import psycopg
    from psycopg.conninfo import make_conninfo
    name = f"mgmt_{uuid4().hex[:12]}"
    with psycopg.connect(base, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {name}")
    try:
        yield make_conninfo(
            base,
            options=f"-c search_path={name}",
        )
    finally:
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f"DROP SCHEMA {name} CASCADE")
