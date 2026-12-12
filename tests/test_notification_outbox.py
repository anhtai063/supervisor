import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

import pytest

from modules.legacy.config import Config
from modules.legacy.engine import Engine
from modules.legacy.storage import Storage, StorageError, connect
from tests.test_storage import record


URL = "https://receiver.invalid/notify"
NOTICE = {"verdict": "done", "assessment": "done"}


def finalize_notice(store):
    ctx = store.next_round()
    return store.finalize(
        ctx, None, 0, record(ctx, "done"), notification=(Engine._destination_digest(URL), NOTICE),
    )


def test_notice_and_round_commit_together(tmp_path, monkeypatch):
    store = Storage(tmp_path)

    def interrupt(db):
        raise sqlite3.OperationalError("injected failure before commit")

    with monkeypatch.context() as patcher:
        patcher.setattr(store, "_commit", interrupt)
        with pytest.raises(StorageError, match="not confirmed"):
            finalize_notice(store)
    assert store.recent() == []
    assert store.pending_notifications(Engine._destination_digest(URL)) == []
    delivery_id = finalize_notice(store)
    with closing(connect(store.path, "ro")) as db:
        row = db.execute(
            "SELECT delivery_id, verdict FROM notification_outbox JOIN rounds ON delivery_id=write_id",
        ).fetchone()
        assert tuple(row) == (delivery_id, "done")


def test_concurrent_dispatch_uses_stable_id_and_sends_once(tmp_path):
    engine = Engine(Config(token="token", data_dir=str(tmp_path), notify_url=URL))
    delivery_id = finalize_notice(engine.storage)
    with patch("modules.legacy.engine.urlopen") as send, ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: engine.flush_notifications(), range(4)))
    send.assert_called_once()
    assert send.call_args.args[0].get_header("Idempotency-key") == delivery_id
    with closing(connect(engine.storage.path, "ro")) as db:
        assert db.execute("SELECT state FROM notification_outbox").fetchone()[0] == "delivered"


def test_ambiguous_delivery_is_not_retried_after_restart(tmp_path):
    engine = Engine(Config(token="token", data_dir=str(tmp_path), notify_url=URL))
    first = finalize_notice(engine.storage)
    second = finalize_notice(engine.storage)
    digest = Engine._destination_digest(URL)
    assert engine.storage.claim_notification(first, "f" * 64) is None
    assert engine.storage.claim_notification(first, digest) == NOTICE

    restarted = Engine(engine.cfg)
    restarted.storage.reconcile_startup()
    with patch("modules.legacy.engine.urlopen", side_effect=OSError("synthetic timeout")) as send:
        restarted.flush_notifications()
        restarted.flush_notifications()
    send.assert_called_once()
    assert send.call_args.args[0].get_header("Idempotency-key") == second
    with closing(connect(restarted.storage.path, "ro")) as db:
        assert {tuple(row) for row in db.execute("SELECT delivery_id, state FROM notification_outbox")} == {
            (first, "ambiguous"), (second, "ambiguous"),
        }
