"""R2 checks across the deployed MCP entry points and SQLite restart boundary."""

import asyncio
import json
import sqlite3
from contextlib import closing
from threading import Event
from unittest.mock import Mock

import pytest

from modules.legacy.config import Config
from modules.legacy.storage import Storage, StorageError, connect
from tests.conftest import TOKEN, start_server
from tests.support.mcp import mcp_session
from modules.verification.application.verifier import Verifier, VerifyResult


REPORT = {"request_id": "integration-1", "summary": "verify", "commit": "a" * 40}


async def test_disconnect_restart_replay_and_webhook_ambiguity(tmp_path, monkeypatch):
    cfg = Config(token=TOKEN, host="127.0.0.1", port=0, data_dir=str(tmp_path),
                 notify_url="https://receiver.invalid/notify")
    started = Event()
    release = Event()

    def verify(self, commit):
        assert commit == REPORT["commit"]
        started.set()
        assert release.wait(10)
        return VerifyResult("pass", tasks_md="")

    verify_mock = Mock(side_effect=verify)
    monkeypatch.setattr(Verifier, "verify", lambda self, commit: verify_mock(self, commit))
    send = Mock(side_effect=OSError("webhook acknowledgement lost"))
    monkeypatch.setattr("modules.legacy.engine.urlopen", send)

    with start_server(cfg) as (base, _):
        async with mcp_session(base + "/v2") as session:
            waiter = asyncio.create_task(session.call_tool("report_and_wait", REPORT))
            try:
                assert await asyncio.to_thread(started.wait, 5)
                waiter.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiter
            finally:
                release.set()

    storage = Storage(tmp_path)
    with closing(connect(storage.path, "ro")) as db:
        row = db.execute(
            "SELECT response_json, notification_outbox.state, delivery_id "
            "FROM requests JOIN rounds USING (workflow_id, session_no, round_no) "
            "JOIN notification_outbox ON delivery_id=write_id",
        ).fetchone()
        assert row["state"] == "ambiguous"
        assert send.call_args.args[0].get_header("Idempotency-key") == row["delivery_id"]
    verify_mock.assert_called_once()
    send.assert_called_once()

    with start_server(cfg) as (base, _):
        async with mcp_session(base + "/v2") as session:
            replay = await session.call_tool("report_and_wait", REPORT)
            assert not replay.isError and replay.content[0].text == row["response_json"]
            assert json.loads(replay.content[0].text)["verdict"] == "done"
        assert len(storage.recent()) == 1
        verify_mock.assert_called_once()
        send.assert_called_once()
        async with mcp_session(base) as session:
            legacy = await session.call_tool(
                "report_and_wait", {"summary": "BLOCKED: legacy reason", "commit": REPORT["commit"]},
            )
            assert not legacy.isError
            assert json.loads(legacy.content[0].text)["assessment"] == "legacy reason"
    assert len(storage.recent()) == 2
    assert send.call_count == 2


@pytest.mark.parametrize("fault", ["claim_ack", "before_commit", "after_commit"])
async def test_faults_across_claim_finalize_and_restart(tmp_path, monkeypatch, fault):
    cfg = Config(token=TOKEN, host="127.0.0.1", port=0, data_dir=str(tmp_path))
    verifier = Mock(return_value=VerifyResult("pass", tasks_md=""))
    monkeypatch.setattr(Verifier, "verify", lambda self, commit: verifier(commit))
    claim = Storage.claim_request

    def lose_claim_ack(self, request_id, owner):
        assert claim(self, request_id, owner) is not None
        raise StorageError("injected loss of claim acknowledgement")

    def fail_commit(db):
        if fault == "after_commit":
            db.commit()
        raise sqlite3.OperationalError("injected finalization failure")

    with start_server(cfg) as (base, _):
        with monkeypatch.context() as patch:
            if fault == "claim_ack":
                patch.setattr(Storage, "claim_request", lose_claim_ack)
            else:
                patch.setattr(Storage, "_commit", staticmethod(fail_commit))
            async with mcp_session(base + "/v2") as session:
                first = await session.call_tool("report_and_wait", REPORT)

    committed = fault == "after_commit"
    assert first.isError == (not committed)
    with start_server(cfg) as (base, _):
        async with mcp_session(base + "/v2") as session:
            replay = await session.call_tool("report_and_wait", REPORT)
            if committed:
                assert not replay.isError and replay.content[0].text == first.content[0].text
            else:
                assert replay.isError and "reconcile before retrying" in replay.content[0].text

    storage = Storage(tmp_path)
    with closing(connect(storage.path, "ro")) as db:
        state, round_no = db.execute("SELECT state, round_no FROM requests").fetchone()
    assert state == ("finalized" if committed else "reconcile")
    assert round_no == (1 if committed else None)
    assert len(storage.recent()) == int(committed)
    assert verifier.call_count == int(fault != "claim_ack")
