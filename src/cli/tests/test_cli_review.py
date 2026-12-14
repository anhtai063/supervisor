"""Production CLI and Connector exercised against a fake MCP and local Git."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest


@pytest.fixture
def cli(tmp_path, monkeypatch):
    src = Path(__file__).resolve().parents[1] / "src"
    monkeypatch.syspath_prepend(str(src / "cli"))
    monkeypatch.syspath_prepend(str(src / "mcp_tool" / "connector"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    import supervisor_cli
    return supervisor_cli


class FakeWorkflow:
    def __init__(self, cli, checkout):
        self.binding = cli.Binding(checkout, str(uuid4()), str(uuid4()), "https://test/mcp", uuid4().hex)
        self.settings = dict(task_ids=["TASK"], manifest_revision=4, allowed_prefixes=["tasks/"],
                             main_branch="main", review_branch="review", review_branch_revision=1, stop_active=False)
        self.requests = {}
        self.published = []
        self.review = None
        self.revoked = False

    @asynccontextmanager
    async def session(self, url, token):
        assert url == self.binding.mcp_url and token == self.binding.token
        if self.revoked:
            from mcp.shared.exceptions import McpError
            from mcp.types import ErrorData
            from supervisor_connector.infrastructure import ACCESS_DENIED
            raise McpError(ErrorData(code=-32001, message=ACCESS_DENIED))
        yield self

    async def list_tools(self):
        from mcp.types import Tool
        names = ("get_review_settings", "get_review_submission_status", "submit_for_review",
                 "get_github_review_context")
        schema = {"type": "object", "required": ["workflow_id"], "properties": {"workflow_id": {"type": "string"}}}
        return SimpleNamespace(tools=[Tool(name=name, inputSchema=schema) for name in names])

    async def call_tool(self, name, args):
        from mcp.types import CallToolResult, TextContent
        assert args.pop("workflow_id") == self.binding.workflow_id
        await asyncio.sleep(0)
        request = args.get("request_id")
        if name == "get_review_settings":
            data = self.settings
        elif name == "get_review_submission_status":
            data = self.requests.get(request, dict(status="unknown_request", request_id=request))
        elif name == "submit_for_review":
            assert request not in self.requests
            self.published.append(args)
            data = self.requests[request] = dict(status="queued", request_id=request)
        else:
            assert name == "get_github_review_context"
            assert args["pull_number"] == 31
            data = self.review
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(data))])


def test_submit_with_git_and_reconcile(cli, tmp_path, monkeypatch, capsys):
    from supervisor_connector.domain import Checkout
    repo = tmp_path / "checkout"
    remote = tmp_path / "upstream"
    repo.mkdir()
    monkeypatch.chdir(repo)
    git = cli.infrastructure._git
    git("init", "-b", "main")
    git("init", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    git("-c", "user.name=QA", "-c", "user.email=qa@example.com", "-c", "commit.gpgsign=false",
        "commit", "--allow-empty", "-m", "seed")
    sha = cli.infrastructure.head()
    linked = Checkout(str(repo.resolve()), "https://example.com/test/repo.git")
    workflow = FakeWorkflow(cli, linked)
    vault = SimpleNamespace(load=lambda root: workflow.binding)
    monkeypatch.setattr(cli.infrastructure, "Vault", lambda: vault)
    monkeypatch.setattr(cli.infrastructure, "session", workflow.session)

    def local_git(*args, **kwargs):
        if args[:2] == ("remote", "get-url"):
            return linked.remote
        return git(*args, **kwargs)

    monkeypatch.setattr(cli.infrastructure, "_git", local_git)
    assert cli.main(["submit", "--no-wait"]) == 0
    submission, = workflow.published
    assert submission["branch"] == "tasks/task-" + sha
    assert submission["commit"] == sha
    assert git("ls-remote", "--refs", "origin") == sha + "\trefs/heads/" + submission["branch"]
    assert git("branch", "--show-current") == "main"
    assert cli.main(["submit", "--no-wait"]) == 0
    assert cli.main(["submit", "--new"]) == 1
    assert len(workflow.published) == 1
    request = submission["request_id"]
    snapshot = dict(project_id=workflow.binding.project_id, workflow_id=workflow.binding.workflow_id,
                    request_id=request, head_sha=sha, base_sha="a"*40, pull_number=31, task_id="TASK",
                    pull_url="https://github.com/test/repo/pull/31", review_marker="marker",
                    manifest_revision=4, status="pending")
    workflow.review = dict(snapshot, status="approved")
    result = workflow.requests[request]
    result.update(status="finished", review=dict(status="ready", context=snapshot),
                  preflight=dict(status="pass", resolved_commit=sha))
    assert cli.main(["status"]) == 0
    assert "Review approved" in capsys.readouterr().out
    workflow.review["base_sha"] = "b"*40
    assert cli.main(["review"]) == 1
    assert "Review approved" not in capsys.readouterr().out
    result["merge"] = dict(state="completed", sha="c"*40)
    assert cli.main(["review", request]) == 0
    assert "Release SHA " + "c"*40 in capsys.readouterr().out
    assert cli.main(["submit", "--new"]) == 1
    result["merge"] = dict(state="blocked")
    assert cli.main(["submit", "--new", "--no-wait"]) == 0
    assert workflow.published[-1]["request_id"] != request
    credential = workflow.binding.token
    assert all(credential not in path.read_text() for path in (tmp_path / "Supervisor").rglob("*.json"))

    workflow.settings.update(auto_merge=True, review_branch_revision=2)
    git("push", "origin", "HEAD:refs/heads/main")
    git("-c", "user.name=QA", "-c", "user.email=qa@example.com", "-c", "commit.gpgsign=false",
        "commit", "--allow-empty", "-m", "candidate")
    candidate = cli.infrastructure.head()
    assert cli.main(["submit", "--no-wait"]) == 1
    assert "Auto-merge requires" in capsys.readouterr().err
    assert candidate not in git("ls-remote", "--refs", "origin")
    assert cli.infrastructure.release_parent_matches(linked, candidate, "main", "main")
    git("push", "origin", sha + ":refs/heads/review")
    assert cli.main(["submit", "--no-wait"]) == 0
    assert workflow.published[-1]["commit"] == candidate
    git("push", "origin", candidate + ":refs/heads/review")
    assert not cli.infrastructure.release_parent_matches(linked, candidate, "review", "main")


async def test_observe_publishing_without_resubmission(cli, monkeypatch):
    from mcp.types import CallToolResult, TextContent
    states = iter(("publishing", "finished"))

    async def call(name, args):
        assert name == "get_review_submission_status" and args == {"request_id": "req"}
        data = dict(status=next(states), request_id="req")
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(data))])

    async def instant(delay):
        assert delay <= 2

    monkeypatch.setattr(asyncio, "sleep", instant)
    result = await cli.review.wait_for_pull(call, dict(status="queued", request_id="req"))
    assert result["status"] == "finished"


@pytest.mark.parametrize("failure", ["stop", "task", "collision", "prefix", "remote", "stale", "merge_commit"])
async def test_submit_fails_closed(cli, tmp_path, monkeypatch, failure):
    from supervisor_connector.domain import Checkout
    checkout = Checkout(str(tmp_path), "https://example.com/test/repo.git")
    workflow = FakeWorkflow(cli, checkout)
    settings = workflow.settings
    if failure == "stop":
        settings["stop_active"] = True
    elif failure == "task":
        settings["task_ids"].append("TASK2")
    elif failure == "collision":
        settings["main_branch"] = "tasks/task-" + "a"*40
    elif failure == "prefix":
        settings["allowed_prefixes"] = []
    elif failure == "merge_commit":
        settings["auto_merge"] = True
    monkeypatch.setattr(cli.infrastructure, "head", lambda: "a"*40)
    monkeypatch.setattr(cli.infrastructure, "checkout", lambda: checkout)

    def git(*args, **kwargs):
        if failure == "merge_commit":
            assert "--format=%P" in args
            return "b"*40 + " " + "c"*40
        assert failure == "remote" and args[:2] == ("remote", "get-url")
        return "https://example.com/other.git"

    monkeypatch.setattr(cli.infrastructure, "_git", git)
    if failure == "stale":
        monkeypatch.setattr(cli.infrastructure, "push_task", lambda *_: settings.update(stop_active=True))

    async def call(name, args):
        return await workflow.call_tool(name, {**args, "workflow_id": workflow.binding.workflow_id})

    with pytest.raises(ValueError):
        await cli.review.submit(call, cli.infrastructure, workflow.binding, None, None, lambda _: None)
    assert not workflow.published


async def test_simultaneous_projects_and_revoked_a(cli, tmp_path, monkeypatch):
    from supervisor_connector.domain import Checkout
    a, b = [FakeWorkflow(cli, Checkout(str(tmp_path / repo), f"https://example.com/org/{repo}.git"))
            for repo in ("a", "b")]
    by_token = {item.binding.token: item for item in (a, b)}
    monkeypatch.setattr(cli.infrastructure, "session", lambda url, token: by_token[token].session(url, token))
    monkeypatch.setattr(cli.infrastructure, "head", lambda: "a"*40)
    monkeypatch.setattr(cli.infrastructure, "push_task", lambda *_: None)

    def invoke(item, command):
        args = SimpleNamespace(command=command, task=None, new=False, no_wait=True)
        vault = SimpleNamespace(load=lambda root: item.binding)
        return cli.change_review(args, item.binding.checkout, vault)

    assert await asyncio.gather(invoke(a, "submit"), invoke(b, "submit")) == [0, 0]
    assert a.published[0]["request_id"] != b.published[0]["request_id"]
    a.revoked = True
    async with asyncio.timeout(5):
        denied, allowed = await asyncio.gather(invoke(a, "review"), invoke(b, "review"), return_exceptions=True)
    assert cli.infrastructure.access_denied(denied)
    assert allowed == 0
