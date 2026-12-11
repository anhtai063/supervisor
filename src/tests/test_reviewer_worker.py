import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from reviewer import reviewer_worker as worker
from tests.gitrepo import Sandbox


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


@pytest.mark.asyncio
async def test_provider_proxy_forwards_only_approved_model_without_exposing_key(monkeypatch):
    import httpx
    from credential_vault import Secret
    from reviewer import provider_proxy
    from reviewer_provider import Provider

    provider = Provider("https://provider.example.test/v1", "large", "small", Secret("provider-test-key"))
    calls = []

    def upstream(request):
        calls.append(request)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              content=b"event: response.completed\n\ndata: {}\n\n")

    make_client = httpx.AsyncClient
    root = None
    async with make_client() as caller:
        with monkeypatch.context() as patch:
            patch.setattr(provider_proxy.httpx, "AsyncClient", lambda **kwargs: make_client(
                transport=httpx.MockTransport(upstream), **kwargs,
            ))
            async with provider_proxy.reviewer_proxy(provider, provider.cheap_model) as root:
                assert (await caller.post(root + "/chat/completions", json={"model": "small"})).status_code == 404
                assert (await caller.post(root + "/responses", json={"model": "large"})).status_code == 400
                assert calls == []
                result = await caller.post(root + "/responses", json={"model": "small", "store": True},
                                           headers={"Authorization": "Bearer caller-key"})
                assert result.status_code == 200
                assert result.headers["content-type"].startswith("text/event-stream")
                assert b"response.completed" in result.content
                assert "provider-test-key" not in result.text
                request, = calls
                assert str(request.url) == "https://provider.example.test/v1/responses"
                assert request.headers["Authorization"] == "Bearer provider-test-key"
                assert json.loads(request.content) == {"model": "small", "store": False}
        assert root is not None
        with pytest.raises(httpx.ConnectError):
            await caller.post(root + "/responses", json={"model": "small"})
