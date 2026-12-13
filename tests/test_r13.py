"""Keep command diagnostics private across MCP, logs and PostgreSQL."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256

import httpx
import psycopg
import pytest

from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize
from modules.ops.infrastructure.sqlite_snapshot import read_snapshot
from modules.verification.application.execution import CommandResult
from modules.verification.application.verifier import Verifier
from tests.gitrepo import Sandbox
from tests.support.mcp import managed_server, mcp_session


@pytest.mark.parametrize(("failure", "code", "phase"), [
    ("fetch", "git_fetch_failed", "git"), ("resolve", "git_resolve_failed", "git"),
    ("create", "git_worktree_add_failed", "git"), ("cleanup", "test_failed", "test"),
    ("build", "build_failed", "build"), ("test", "test_failed", "test"),
    ("timeout", "test_timeout", "test"), ("internal", "verifier_internal_error", "internal"),
])
async def test_diagnostic_destinations(tmp_path, schema_dsn, monkeypatch, caplog, failure, code, phase):
    raw = "https://user:fixture-git-pass@git.invalid\nAuthorization: Bearer fixture-auth-value\nENV_NAME=fixture-env-value"
    secrets = ("fixture-git-pass", "fixture-auth-value", "fixture-env-value", "fixture-chained-cause")
    repo = Sandbox(tmp_path)
    sha = repo.commit({"TASKS.md": "- [ ] verify\n"})
    original = Verifier._run

    def run(self, args, cwd, *other, **kwargs):
        if cwd:
            return CommandResult(None if failure == "timeout" else 5, raw, failure == "timeout")
        command = args[3:5]
        if command[0] == "fetch" and failure == "internal":
            raise RuntimeError(raw) from OSError("fixture-chained-cause")
        if ((command[0] == "fetch" and failure == "fetch")
                or (command[0] == "rev-parse" and failure == "resolve")
                or (command == ["worktree", "add"] and failure == "create")):
            return CommandResult(128, raw, False)
        result = original(self, args, cwd, *other, **kwargs)
        if command == ["worktree", "remove"] and failure == "cleanup":
            raise OSError(raw)
        return result

    monkeypatch.setattr(Verifier, "_run", run)
    with managed_server(schema_dsn, repo, isolation={"export_tree": False}, max_same_error=2,
                        build_cmd="build" if failure == "build" else "", test_cmd="test") as target:
        assert httpx.post(target.base + "/mcp", json={}).status_code == 401
        async with mcp_session(target.base, token=target.agent) as session:
            input_fields = {"workflow_id": str(target.workflow), "summary": "synthetic report", "commit": sha}
            first = await session.call_tool("report_and_wait", {**input_fields, "request_id": "first"})
            second = await session.call_tool("report_and_wait", {**input_fields, "request_id": "second"})
            assert not first.isError and not second.isError
    first, second = (json.loads(item.content[0].text) for item in (first, second))
    assert first["verdict"] == "continue" and second["verdict"] == "blocked"
    for result in (first, second):
        assert f"code={code}" in result["next_instruction"] and f"phase={phase}" in result["next_instruction"]
    if failure == "resolve":
        assert "128" in first["next_instruction"]
    if failure == "cleanup":
        assert "worktree_remove_error" in caplog.text
    with psycopg.connect(schema_dsn) as db:
        rows = db.execute(
            "SELECT verification, response, review FROM managed_report_requests "
            "WHERE project_id = %s AND workflow_id = %s ORDER BY round_no", (target.project, target.workflow),
        ).fetchall()
    assert [row[1] for row in rows] == [first, second]
    assert all(row[0]["diagnostic_code"] == code and row[0]["verifier_phase"] == phase for row in rows)
    wire = json.dumps([first, second, rows]) + caplog.text
    for secret in secrets:
        assert secret not in wire


@pytest.mark.parametrize("damage", ["truncated", "extra_column", "unknown_table", "version"])
def test_invalid_snapshot_cannot_be_upgraded_or_repaired_during_inspection(tmp_path, damage):
    source = tmp_path / "source.sqlite"
    with closing(connect(source, "rwc")) as db:
        initialize(db)
        if damage == "extra_column":
            db.execute("ALTER TABLE workflows ADD COLUMN untrusted TEXT")
        elif damage == "unknown_table":
            db.execute("CREATE TABLE unknown_source (id INTEGER PRIMARY KEY)")
        elif damage == "version":
            db.execute("PRAGMA user_version = 1")
    if damage == "truncated":
        source.write_bytes(source.read_bytes()[:64])
    before = sha256(source.read_bytes()).digest()
    with pytest.raises((StorageError, sqlite3.DatabaseError)):
        read_snapshot(source)
    assert sha256(source.read_bytes()).digest() == before
    assert list(tmp_path.iterdir()) == [source]
