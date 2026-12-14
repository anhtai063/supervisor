"""Exercise report ownership and replay across real listener restarts."""

import asyncio
import json
from threading import Event
from unittest.mock import Mock

import pytest

from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
from modules.verification.application.verifier import Verifier
from modules.workflow.infrastructure.managed_report_storage import ManagedReportStorage
from modules.bootstrap.interface.server import Config
from tests.conftest import start_server
from tests.gitrepo import Sandbox
from tests.support.mcp import managed_server, mcp_session


def restart(dsn, target):
    router = build_managed_router(dsn, str(target.profile))
    return start_server(Config(host="127.0.0.1", port=0), managed_router=router)


async def test_disconnect_restart_replay(tmp_path, monkeypatch, schema_dsn):
    repo = Sandbox(tmp_path)
    sha = repo.commit({"TASKS.md": "- [ ] next task\n"})
    started = Event()
    release = Event()
    original = Verifier.verify

    def verify(self, commit):
        assert commit == sha
        started.set()
        assert release.wait(10)
        return original(self, commit)

    verify_mock = Mock(side_effect=verify)
    monkeypatch.setattr(Verifier, "verify", lambda self, commit: verify_mock(self, commit))
    with managed_server(schema_dsn, repo) as target:
        report = {"workflow_id": str(target.workflow), "request_id": "integration-1",
                  "summary": "verify", "commit": sha}
        async with mcp_session(target.base, token=target.agent) as client:
            waiter = asyncio.create_task(client.call_tool("report_and_wait", report))
            try:
                assert await asyncio.to_thread(started.wait, 5)
                waiter.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiter
            finally:
                release.set()

    storage = ManagedReportStorage(schema_dsn)
    scope = target.project, target.workflow
    record = storage.status(*scope, report["request_id"])
    assert record.state == "finalized"
    assert record.response["verdict"] == "continue"
    with restart(schema_dsn, target) as (base, _):
        async with mcp_session(base, token=target.agent) as client:
            replay = await client.call_tool("report_and_wait", report)
            assert not replay.isError and json.loads(replay.content[0].text) == record.response
            assert storage.session_counters(*scope)[0] == 1
            blocked = await client.call_tool("report_and_wait", {
                **report, "request_id": "block", "summary": "BLOCKED: sensitive reason",
            })
            assert not blocked.isError and json.loads(blocked.content[0].text)["verdict"] == "blocked"
            assert "sensitive reason" not in blocked.content[0].text
    verify_mock.assert_called_once()


@pytest.mark.parametrize("fault", ["claim_ack", "before_commit", "after_commit"])
async def test_faults_across_claim_finalize_and_restart(tmp_path, monkeypatch, schema_dsn, fault):
    repo = Sandbox(tmp_path)
    sha = repo.commit({"TASKS.md": "- [ ] verify\n"})
    verifier = Mock(side_effect=Verifier.verify)
    monkeypatch.setattr(Verifier, "verify", lambda self, commit: verifier(self, commit))
    claim = ManagedReportStorage.claim
    finalize = ManagedReportStorage.finalize

    def lose_claim_ack(self, *args):
        assert claim(self, *args) is not None
        raise ConnectionError("injected loss of claim acknowledgement")

    def fail_commit(self, *args, **kwargs):
        if fault == "after_commit":
            assert finalize(self, *args, **kwargs)
        raise ConnectionError("injected finalization failure")

    with managed_server(schema_dsn, repo) as target:
        report = {"workflow_id": str(target.workflow), "request_id": "integration-1",
                  "summary": "verify", "commit": sha}
        with monkeypatch.context() as patch:
            if fault == "claim_ack":
                patch.setattr(ManagedReportStorage, "claim", lose_claim_ack)
            else:
                patch.setattr(ManagedReportStorage, "finalize", fail_commit)
            async with mcp_session(target.base, token=target.agent) as client:
                first = await client.call_tool("report_and_wait", report)
                assert first.isError

    with restart(schema_dsn, target) as (base, _):
        async with mcp_session(base, token=target.agent) as client:
            replay = await client.call_tool("report_and_wait", report)
            assert not replay.isError
            value = json.loads(replay.content[0].text)
            record = ManagedReportStorage(schema_dsn).status(target.project, target.workflow, report["request_id"])
            if fault == "after_commit":
                assert record.state == "finalized" and record.response == value
                assert value["verdict"] == "continue"
            else:
                assert record.state == value["status"] == "interrupted"
                assert value["result"] is None
    assert verifier.call_count == int(fault != "claim_ack")
