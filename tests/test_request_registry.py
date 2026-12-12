import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from modules.legacy import storage
from modules.legacy.storage import DB_NAME, RequestConflict, Storage, StorageError, connect
from tests.test_storage import record


FINGERPRINT = "a" * 64


def seed_r1(root):
    path = root / DB_NAME
    with closing(connect(path, "rwc")) as db:
        for version, sql in enumerate(storage._MIGRATIONS[:2], 1):
            db.executescript(sql)
            db.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                       (version, storage._CHECKSUMS[version - 1][1], storage.utc_now()))
        db.execute("PRAGMA user_version=2")
        db.execute("INSERT INTO sessions VALUES (1, 1, 1, NULL, 0, 0, 1)")
        db.execute("INSERT INTO rounds VALUES (1, 1, 1, 1, NULL, 'done', '{}', 'live')")
    return path


def test_r1_upgrade_preserves_rounds_and_is_repeatable(tmp_path):
    path = seed_r1(tmp_path)
    for _ in range(2):
        store = Storage(tmp_path)
        assert store.next_round().session == 2
        with closing(connect(path, "ro")) as db:
            storage.validate_contents(db)
            assert tuple(db.execute("SELECT * FROM rounds").fetchone()) == (
                1, 1, 1, 1, None, "done", "{}", "live",
            )


def test_interrupted_upgrade_leaves_original_schema_and_round(tmp_path, monkeypatch):
    path = seed_r1(tmp_path)
    migrate = storage._apply_migrations

    def interrupt(db, previous):
        migrate(db, previous)
        raise sqlite3.OperationalError("injected interruption before commit")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_apply_migrations", interrupt)
        with pytest.raises(StorageError, match="cannot open"):
            Storage(tmp_path)
    with closing(connect(path, "ro")) as db:
        storage.validate_contents(db, version=2)
        assert db.execute("SELECT verdict FROM rounds").fetchone()[0] == "done"
    assert Storage(tmp_path).next_round().session == 2


def test_registry_conflict_and_atomic_single_round(tmp_path):
    store = Storage(tmp_path)
    assert store.register_request("req-1", FINGERPRINT).state == "registered"
    with pytest.raises(RequestConflict):
        store.register_request("req-1", "b" * 64)
    assert store.transition_request("req-1", "registered", "running")
    assert not store.transition_request("req-1", "registered", "running")
    response = {"verdict": "continue", "assessment": "ok", "next_instruction": "next task"}
    ctx = store.next_round()
    store.finalize(ctx, None, 0, record(ctx), request_id="req-1", response=response)
    replay = Storage(tmp_path).register_request("req-1", FINGERPRINT)
    assert replay.state == "finalized"
    assert json.loads(replay.response_json) == response
    next_ctx = store.next_round()
    with pytest.raises(StorageError, match="not running"):
        store.finalize(next_ctx, None, 0, record(next_ctx), request_id="req-1", response=response)
    assert len(store.recent()) == 1


def test_registry_state_and_round_roll_back_together(tmp_path, monkeypatch):
    store = Storage(tmp_path)
    store.register_request("req-1", FINGERPRINT)
    assert store.transition_request("req-1", "registered", "running")
    ctx = store.next_round()

    def interrupt(db):
        raise sqlite3.OperationalError("injected interruption before commit")

    monkeypatch.setattr(store, "_commit", interrupt)
    with pytest.raises(StorageError, match="not confirmed"):
        store.finalize(ctx, None, 0, record(ctx), request_id="req-1", response={"verdict": "continue"})
    assert store.recent() == []
    assert store.register_request("req-1", FINGERPRINT).state == "running"
    assert store.transition_request("req-1", "running", "reconcile")
    with pytest.raises(StorageError, match="transition was not confirmed"):
        store.transition_request("req-1", "reconcile", "running")


def test_concurrent_registration_and_transition(tmp_path):
    store = Storage(tmp_path)

    def contend(_):
        store.register_request("req-1", FINGERPRINT)
        return store.transition_request("req-1", "registered", "running")

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(contend, range(4))) == 1


def test_queue_survives_restart_and_has_one_claim_per_workflow(tmp_path):
    store = Storage(tmp_path)
    for request_id in ("req-1", "req-2"):
        store.register_request(request_id, FINGERPRINT, executable=("c" * 40, False))
    restarted = Storage(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [
            pool.submit(store.claim_request, "req-1", "worker-a"),
            pool.submit(restarted.claim_request, "req-2", "worker-b"),
        ]
        claims = [attempt.result() for attempt in attempts]
    assert sum(claim is not None for claim in claims) == 1
    claim = next(claim for claim in claims if claim is not None)
    assert claim.commit_oid == "c" * 40
    assert not claim.self_blocked
    assert restarted.reconcile_claim(claim)
    waiting_id = "req-2" if claim.request_id == "req-1" else "req-1"
    assert restarted.claim_request(waiting_id, "worker-c") is not None


def test_revoked_owner_cannot_finalize_or_modify_queue(tmp_path):
    store = Storage(tmp_path)
    store.register_request("req-1", FINGERPRINT, executable=("c" * 40, False))
    claim = store.claim_request("req-1", "worker-a")
    assert claim is not None
    ctx = store.next_round()
    response = {"verdict": "continue"}
    with pytest.raises(StorageError, match="requires a worker claim"):
        store.finalize(ctx, None, 0, record(ctx), request_id="req-1", response=response)

    assert Storage(tmp_path).reconcile_claim(claim)
    assert not store.reconcile_claim(claim)
    assert not store.transition_request("req-1", "reconcile", "running")
    with pytest.raises(StorageError, match="stale request owner"):
        store.finalize(ctx, None, 0, record(ctx), request_id="req-1", response=response, claim=claim)
    assert store.recent() == []
    assert store.register_request("req-1", FINGERPRINT).state == "reconcile"
