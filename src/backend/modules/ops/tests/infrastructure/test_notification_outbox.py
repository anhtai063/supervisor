"""Historical deliveries are archived, never dispatched by the managed runtime."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize
from modules.ops.infrastructure.sqlite_snapshot import read_snapshot


def source_with_notice(tmp_path, state):
    source = tmp_path / "notice.db"
    with closing(connect(source, "rwc")) as db:
        initialize(db)
        db.execute("INSERT INTO sessions VALUES (1,1,1,NULL,0,1,1)")
        db.execute("INSERT INTO rounds VALUES (1,1,1,1,'delivery','continue','{}','live')")
        db.execute("INSERT INTO notification_outbox VALUES ('delivery',?,'{}',?,'stamp')", ("0" * 64, state))
    return source


@pytest.mark.parametrize("state", ["pending", "sending"])
def test_unresolved_delivery_blocks_import(tmp_path, state):
    source = source_with_notice(tmp_path, state)
    with pytest.raises(StorageError, match="reconcile"):
        read_snapshot(source)


@pytest.mark.parametrize("state", ["ambiguous", "delivered"])
def test_notice_and_round_keep_stable_identity_without_redelivery(tmp_path, state):
    source = source_with_notice(tmp_path, state)
    original = source.read_bytes()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(read_snapshot, [source, source])
    assert first == second and source.read_bytes() == original
    notice, = first[0]["notification_outbox"]
    assert notice["state"] == state
    assert notice["delivery_id"] == first[0]["rounds"][0]["write_id"]
