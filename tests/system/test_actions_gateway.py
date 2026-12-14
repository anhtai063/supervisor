"""Callback boundary and repository pinning with no live network."""
import base64
import hashlib
from types import SimpleNamespace

import httpx
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from modules.bootstrap.interface.actions import ingress
from modules.verification.infrastructure.actions_repository import ActionsReader
from modules.verification.infrastructure.github_review import PatReview
from tests.test_merge_github import GitHub, BASE, HEAD, TREE, PATH


def test_exact_callback_paths_and_independent_auth():
    calls = []

    def verify(token):
        if token != "valid":
            raise ValueError()
        return {"run_id": "10"}

    def process(claims, *, report):
        calls.append((claims, report))
        return None if report else {"pull_number": 1}

    with TestClient(ingress(Starlette(), SimpleNamespace(verify=verify),
                            SimpleNamespace(process=process))) as client:
        path = "/api/actions/authorize"
        assert client.post(path).status_code == 403
        assert client.post(path, headers={"Authorization": "Bearer invalid"}).status_code == 403
        client.headers["Authorization"] = "Bearer valid"
        assert client.get(path).status_code == 403
        for other in (path + "/", "/mcp", "/api/admin/projects"):
            assert client.post(other, follow_redirects=False).status_code == 404
        assert not calls
        result = client.post(path, json={"pull_number": 99})
        assert result.json() == {"pull_number": 1}
        assert result.headers["cache-control"] == "no-store"
        assert client.post("/api/actions/report", json={"merge_sha": "forged"}).status_code == 204
        assert calls == [({"run_id": "10"}, False), ({"run_id": "10"}, True)]


@pytest.mark.parametrize("tamper", ["none", "base", "head", "branch", "bypass"])
def test_actions_repository(tmp_path, monkeypatch, tamper):
    github = GitHub("direct")
    if tamper == "bypass":
        github.rules["/rulesets/1"]["bypass_actors"] = [{"actor_type": "Integration", "actor_id": 42}]
    token = tmp_path / "token"
    token.write_text("github_pat_" + "x" * 40)
    review = PatReview(dict(auth="pat", token_file=str(token), reviewer_ids=[2], owner_id=1,
                            repository_id=100, allow_pr_submission=True))
    reader = ActionsReader(review, dict(ref_ruleset_id=1, workflow_sha256=hashlib.sha256(b"ok").hexdigest()))
    project = SimpleNamespace(git_remote="https://github.com/example/project.git")
    real = httpx.Client

    def respond(request):
        assert request.method == "GET"
        path = request.url.path
        if path == "/user":
            return httpx.Response(200, json={"id": 1})
        if path == PATH:
            return httpx.Response(200, json={"id": 100, "default_branch": "dev" if tamper == "branch" else "main"})
        if "/contents/" in path:
            sha = request.url.params["ref"]
            bad = {"head": HEAD, "base": BASE}.get(tamper) == sha
            data = base64.b64encode(b"bad" if bad else b"ok").decode()
            return httpx.Response(200, json={"type": "file", "encoding": "base64", "content": data})
        return github.handle(request)

    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(respond), **kw))
    if tamper != "none":
        with pytest.raises(ValueError), reader.repository(project, github.original) as repo:
            repo.prepare()
    else:
        with reader.repository(project, github.original) as repo:
            assert repo.prepare() == TREE
            with pytest.raises(ValueError):
                repo.merge()
            with pytest.raises(ValueError):
                repo.promote(HEAD)
