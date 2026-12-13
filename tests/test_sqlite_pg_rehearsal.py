"""Exercise an offline R7 checkpoint against disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import os
from threading import Barrier
from uuid import uuid4

import pytest

from modules.ops.infrastructure import sqlite_pg_rehearsal as rehearsal
from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize, validate_contents


def test_sqlite_postgres_rehearsal(tmp_path, monkeypatch):
    dsn = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("requires disposable PostgreSQL")
    from psycopg import connect as pg_connect, sql

    schema = f"mp60_rehearsal_{uuid4().hex}"
    rollback_schema = schema + "_rollback"
    source = tmp_path / "source.sqlite3"
    with closing(connect(source, "rwc")) as db:
        initialize(db)
        db.executescript("""
            INSERT INTO sessions VALUES (1,1,1,NULL,0,1,1);
            INSERT INTO rounds VALUES (99,1,1,1,'delivery','continue','{"note":"Tiếng Việt"}','live');
            INSERT INTO legacy_imports VALUES ('legacy','state','history',1,'stamp','cutoff','safe','day',3);
            INSERT INTO llm_budget_days VALUES ('2026-01-01',2);
            INSERT INTO requests VALUES (1,'done',printf('%064d',1),'finalized','a','b',1,1,'{"verdict":"continue"}');
            INSERT INTO requests VALUES (1,'pending',printf('%064d',2),'running','a','b',NULL,NULL,NULL);
            INSERT INTO request_queue VALUES (17,1,'pending',printf('%040d',1),0,'owner',23);
            INSERT INTO notification_outbox VALUES ('delivery',printf('%064d',1),'{}','ambiguous','stamp');
            INSERT INTO task_manifests VALUES (1,2,printf('%040d',1),printf('%064d',1),'stamp');
            INSERT INTO manifest_tasks VALUES (1,2,'T01',3,1,'criterion');
            INSERT INTO coverage_evidence VALUES (1,2,'T01',3,printf('%040d',1),printf('%064d',2),1,1,'stamp');
            INSERT INTO llm_attempts VALUES
                ('first',1,'done','token',1,NULL,'2026-01-01','timeout','strong',
                 'prompt','filter','a','b','c',8,NULL,NULL,'timeout','delivery'),
                ('retry',1,'done','token',2,'first','2026-01-01','success','strong',
                 'prompt','filter','a','b','c',9,12,21,NULL,'delivery');
            INSERT INTO decision_queue VALUES
                ('decision',1,'done','key','external_mcp','decided',10,20,'submit','continue',
                 'scope','{}','digest');
        """)
        validate_contents(db)
        expected = rehearsal._snapshot(db, rehearsal._canonical_layout())
        assert all(expected.values())

    original = sha256(source.read_bytes()).digest()
    barrier = Barrier(4)

    def import_concurrently():
        barrier.wait(timeout=10)
        return rehearsal.import_copy(source, dsn, schema)

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(lambda _: import_concurrently(), range(4)))
        assert sorted(result for result, _ in outcomes) == ["already_imported"] * 3 + ["imported"]
        assert len({digest for _, digest in outcomes}) == 1

        with monkeypatch.context() as patch:
            def fail_after_inserts(*args):
                raise RuntimeError("injected after mirror writes")
            patch.setattr(rehearsal, "_read_mirror", fail_after_inserts)
            with pytest.raises(RuntimeError, match="after mirror writes"):
                rehearsal.import_copy(source, dsn, rollback_schema)

        with pg_connect(dsn) as db:
            assert db.execute("SELECT to_regnamespace(%s)", (rollback_schema,)).fetchone() == (None,)
        assert rehearsal.import_copy(source, dsn, rollback_schema)[0] == "imported"

        restored = tmp_path / "restored.sqlite3"
        rehearsal.restore_copy(restored, dsn, schema)
        with closing(connect(restored, "ro")) as db:
            validate_contents(db)
            assert rehearsal._snapshot(db, rehearsal._canonical_layout()) == expected
        with pytest.raises(FileExistsError):
            rehearsal.restore_copy(restored, dsn, schema)
        with closing(connect(restored)) as db:
            db.execute("UPDATE llm_budget_days SET calls = 3")
        with pytest.raises(StorageError, match="different snapshot"):
            rehearsal.import_copy(restored, dsn, schema)

        with pg_connect(dsn) as db:
            db.execute(sql.SQL("UPDATE {} SET calls = 42").format(sql.Identifier(schema, "llm_budget_days")))
        with pytest.raises(StorageError, match="integrity mismatch"):
            rehearsal.import_copy(source, dsn, schema)
        missing = tmp_path / "corrupt.sqlite3"
        with pytest.raises(StorageError, match="integrity mismatch"):
            rehearsal.restore_copy(missing, dsn, schema)
        assert not missing.exists()
        assert sha256(source.read_bytes()).digest() == original
    finally:
        with pg_connect(dsn) as db:
            for name in (schema, rollback_schema):
                db.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))
