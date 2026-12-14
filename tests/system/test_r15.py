"""Managed repeat signatures and the offline SQLite source boundary."""

import json
from contextlib import closing

import pytest


@pytest.mark.parametrize("journal", [b"", bytes(512), b"rollback journal"])
def test_snapshot_with_possible_writer_is_never_recovered(tmp_path, journal):
    from modules.ops.testing.schema import StorageError, connect, initialize
    from modules.ops.testing.snapshot import read_snapshot

    source = tmp_path / "source.sqlite"
    with closing(connect(source, "rwc")) as db:
        initialize(db)
    sidecar = source.with_name(source.name + "-journal")
    sidecar.write_bytes(journal)
    before = {file: file.read_bytes() for file in tmp_path.iterdir()}
    for _ in range(2):
        with pytest.raises(StorageError, match="offline"):
            read_snapshot(source)
        assert {file: file.read_bytes() for file in tmp_path.iterdir()} == before


A, B, PASS = ("a" * 40, "b" * 40, "c" * 40)
SENTINEL = "synthetic-git-credential-r15"


@pytest.mark.parametrize(("commits", "verdicts", "counts"), [
    ((A, B), ("continue", "continue"), (1, 1)),
    ((A, A), ("continue", "blocked"), (1, 0)),
    ((A, PASS, A), ("continue", "continue", "continue"), (1, 0, 1)),
])
async def test_resolve_repeat_threshold_and_resets(tmp_path, monkeypatch, schema_dsn, commits, verdicts, counts):
    import psycopg

    from modules.verification.api.execution import CommandResult
    from modules.verification.testing.verifier import Verifier
    from modules.workflow.testing.storage import ManagedReportStorage
    from testkit.gitrepo import Sandbox
    from tests.support.mcp import managed_server, mcp_session

    repo = Sandbox(tmp_path)
    valid = repo.commit({"TASKS.md": "- [ ] next task\n"})
    original = Verifier._git

    def run(self, args, *other):
        if args[0] == "merge-base" and args[2] in (A, B):
            return CommandResult(0, "", False)
        if args[0] == "rev-parse" and args[-1] in (A + "^{commit}", B + "^{commit}"):
            return CommandResult(128, f"https://user:{SENTINEL}@git.invalid/repo", False)
        return original(self, args, *other)

    monkeypatch.setattr(Verifier, "_git", run)
    store = ManagedReportStorage(schema_dsn)
    with managed_server(schema_dsn, repo, max_same_error=2) as target:
        scope = target.project, target.workflow
        async with mcp_session(target.base, token=target.agent) as client:
            for i, (commit, verdict, count) in enumerate(zip(commits, verdicts, counts, strict=True)):
                result = await client.call_tool("report_and_wait", {
                    "workflow_id": str(target.workflow), "request_id": f"report-{i}",
                    "summary": "report", "commit": valid if commit == PASS else commit,
                })
                assert not result.isError
                live = result.content[0].text
                assert SENTINEL not in live
                assert json.loads(live)["verdict"] == verdict
                _, signature, same_count = store.session_counters(*scope)
                assert same_count == count
                if commit != PASS:
                    assert "git_resolve_failed" in live
                if i == 0:
                    first_signature = signature
                    assert first_signature
                elif count and commit == A:
                    assert signature == first_signature
                elif commit == B:
                    assert signature and signature != first_signature

    with psycopg.connect(schema_dsn) as db:
        rows = db.execute(
            "SELECT verification, response FROM managed_report_requests WHERE project_id=%s AND workflow_id=%s "
            "ORDER BY request_id", scope,
        ).fetchall()
    assert [row[0]["resolved_commit"] for row in rows] == [valid if commit == PASS else None for commit in commits]
    assert SENTINEL not in json.dumps(rows)


def test_invalid_sha_never_participates_in_trusted_signature(tmp_path, monkeypatch):
    from modules.verification.testing.verifier import Verifier
    from modules.verification.testing.execution import build_process_execution

    def must_not_run(*args):
        pytest.fail("invalid SHA reached the subprocess boundary")

    verifier = Verifier(str(tmp_path), "", "test", 10, execution_factory=build_process_execution)
    monkeypatch.setattr(verifier, "_run", must_not_run)
    first = verifier.verify(f"{A}-{SENTINEL}")
    second = verifier.verify(f"{B}-{SENTINEL}")
    assert first.diagnostic_code == second.diagnostic_code == "commit_invalid"
    assert first.signature == second.signature
    assert first.resolved_commit is second.resolved_commit is None
