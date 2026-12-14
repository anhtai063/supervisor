"""Offline import into an isolated managed project, with no running listener."""
from argparse import Namespace
from contextlib import closing
from hashlib import sha256
import json
from uuid import uuid4

import psycopg
import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.ops.infrastructure.sqlite_snapshot import read_snapshot
from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize
from modules.project.domain.registration import ProjectRegistration
from modules.project.infrastructure.project_registry import ProjectRegistry
from modules.workflow.infrastructure.managed_report_storage import ManagedReportConflict, ManagedReportStorage
from tests.test_management_api import schema_dsn
from tools.import_legacy import apply


def test_rejects_outstanding_work(tmp_path):
    source = tmp_path / "offline.db"
    with closing(connect(source, "rwc")) as db:
        initialize(db)
        db.execute("INSERT INTO requests VALUES (1,'pending',?,'registered','a','b',NULL,NULL,NULL)", ("0" * 64,))
    with pytest.raises(StorageError, match="reconcile"):
        read_snapshot(source)


def test_stopped_import_and_replay(tmp_path, schema_dsn):
    source = tmp_path / "offline.db"
    payload = ["summary", "1234567", ""]
    fingerprint = sha256(json.dumps(payload, separators=(",", ":")).encode()).digest()
    with closing(connect(source, "rwc")) as db:
        initialize(db)
        db.execute("INSERT INTO sessions VALUES (1,1,1,NULL,0,1,1)")
        db.execute("INSERT INTO rounds VALUES (1,1,1,1,'write','continue','{}','live')")
        db.execute("INSERT INTO llm_budget_days VALUES ('2026-01-01',2)")
        db.execute("INSERT INTO requests VALUES (1,'r1',?,'finalized',?,?,1,1,?)",
                   (fingerprint.hex(), "2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z", '{"verdict":"continue"}'))
    args = Namespace(project=uuid4(), workflow=uuid4(), remote="https://example.org/repo.git")
    registry = ProjectRegistry(schema_dsn)
    migrate_postgres(schema_dsn)
    registry.register(ProjectRegistration(args.project, "imported", "Imported", "", args.remote, "main"), args.workflow)
    store = ManagedReportStorage(schema_dsn)
    scope = args.project, args.workflow
    snapshot = read_snapshot(source)
    with pytest.raises(ValueError, match="STOP"):
        apply(schema_dsn, args, *snapshot)
    assert store.set_stop(*scope, True)
    assert apply(schema_dsn, args, *snapshot) == "imported_stopped"
    assert apply(schema_dsn, args, *snapshot) == "already_imported"
    assert store.stop_active(*scope)
    assert store.imported_replay(*scope, "r1", fingerprint).response == {"verdict": "continue"}
    assert store.imported_replay(*scope, "r1", bytes(32)) is None
    with pytest.raises(ManagedReportConflict):
        store.register(*scope, "r1", "0" * 64)
    with psycopg.connect(schema_dsn) as db:
        assert db.execute("SELECT session_rounds FROM project_workflows").fetchall() == [(1,)]
        assert db.execute("SELECT used FROM project_budget_days").fetchall() == [(2,)]
        assert db.execute("SELECT snapshot FROM sqlite_cutovers").fetchone()[0] == snapshot[1]
