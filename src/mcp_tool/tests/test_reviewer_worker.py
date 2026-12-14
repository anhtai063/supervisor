import asyncio
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from mcp_tool.reviewer import reviewer_worker as worker
from mcp_tool.reviewer import activation_client
from tests.gitrepo import Sandbox


def test_activation_client_cleans_up_when_parent_closes_control_pipe(monkeypatch):
    async def exercise():
        active = asyncio.Event()
        stopped = asyncio.Event()

        async def review(request):
            try:
                active.set()
                await asyncio.Future()
            finally:
                stopped.set()

        monkeypatch.setattr(activation_client, "review", review)
        read, write = os.pipe()
        with os.fdopen(read, "rb") as control:
            with os.fdopen(write, "wb"):
                task = asyncio.create_task(activation_client.run({}, control.fileno()))
                await asyncio.wait_for(active.wait(), 5)
            assert await asyncio.wait_for(task, 5) is False
            assert stopped.is_set()

    asyncio.run(exercise())


def test_worker_reviews_two_bound_git_snapshots(tmp_path, monkeypatch):
    sites = [Sandbox(tmp_path / name) for name in ("one", "two")]
    submitted = []

    class Session:
        async def call_tool(self, name, args):
            assert name == "submit_review"
            submitted.append(args)
            return SimpleNamespace(isError=False)

    async def infer(*, snapshot_dir, prompt, model, **kwargs):
        assert (snapshot_dir / "identity.txt").read_text(encoding="utf-8") == model
        assert not (snapshot_dir / ".git").exists()
        assert f'"hard_rule": "next_task"' in prompt
        return {"action": "continue", "reason": "Snapshot verified"}

    monkeypatch.setattr(worker, "run_codex_inference", infer)
    monkeypatch.setenv("SUPERVISOR_REVIEWER_TOKEN_FIXTURE", "fixture-secret")
    assert "SUPERVISOR_REVIEWER_TOKEN_FIXTURE" not in worker.sanitized_codex_env()

    async def exercise():
        operations = []
        for site, label in zip(sites, ("one", "two"), strict=True):
            sha = site.commit({"identity.txt": label}, label)
            project, workflow = str(uuid4()), str(uuid4())
            context = {"project_id": project, "workflow_id": workflow, "commit_sha": sha, "hard_rule": "next_task"}
            digest = hashlib.sha256(json.dumps(context, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            decision = {"decision_id": label, "context": context, "context_digest": digest}
            settings = dict(repo_path=Path(site.repo), codex_bin="unused", model=label,
                            schema_path=Path("unused"), instructions_text="Review the snapshot",
                            workflow_id=workflow)
            assert not await worker.process_one_decision(Session(), decision, project_id=str(uuid4()), **settings)
            operations.append(worker.process_one_decision(Session(), decision, project_id=project, **settings))
        assert await asyncio.gather(*operations) == [True, True]

    asyncio.run(exercise())
    assert {item["decision_id"] for item in submitted} == {"one", "two"}
    assert len({item["workflow_id"] for item in submitted}) == 2
