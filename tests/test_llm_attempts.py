"""The offline archive must not infer refunds or retry an ambiguous provider call."""
from contextlib import closing

import pytest

from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize
from modules.ops.infrastructure.sqlite_snapshot import read_snapshot


def snapshot_source(tmp_path, outcome):
    source = tmp_path / "provider.db"
    with closing(connect(source, "rwc")) as db:
        initialize(db)
        db.execute("INSERT INTO llm_budget_days VALUES ('2026-12-05', 1)")
        db.execute(
            "INSERT INTO llm_attempts VALUES "
            "('first',1,NULL,'round',1,NULL,'2026-12-05',?,'unknown','1','1','stamp',NULL,NULL,NULL,NULL,NULL,NULL,NULL)",
            (outcome,),
        )
    return source


@pytest.mark.parametrize("outcome", ["reserved", "dispatching"])
def test_unresolved_calls_must_be_reconciled_before_import(tmp_path, outcome):
    source = snapshot_source(tmp_path, outcome)
    original = source.read_bytes()
    with pytest.raises(StorageError, match="reconcile"):
        read_snapshot(source)
    assert source.read_bytes() == original


def test_retry_and_usage_are_nullable_per_attempt(tmp_path):
    source = snapshot_source(tmp_path, "invalid_schema")
    with closing(connect(source, "rw")) as db:
        db.execute("UPDATE llm_budget_days SET calls=2")
        db.execute(
            "INSERT INTO llm_attempts VALUES "
            "('retry',1,NULL,'round',2,'first','2026-12-05','success','strong','1','1','a','b','c',9,12,21,NULL,NULL)"
        )
    tables, archive, digest = read_snapshot(source)
    assert read_snapshot(source) == (tables, archive, digest)
    assert tables["llm_budget_days"] == [{"day": "2026-12-05", "calls": 2}]
    first, retry = tables["llm_attempts"]
    assert first["prompt_tokens"] is None and first["completion_tokens"] is None
    assert retry["retry_parent"] == first["attempt_id"]
    assert (retry["prompt_tokens"], retry["completion_tokens"]) == (12, 21)
