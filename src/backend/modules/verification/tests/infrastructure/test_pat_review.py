import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from modules.project.testing.registration import review_branch
from modules.verification.infrastructure import github_review


@pytest.fixture
def pat(tmp_path):
    token = tmp_path / "token"
    token.write_text("github_pat_" + "x" * 40 + "\n", encoding="ascii")
    return {"auth": "pat", "owner_id": 11, "token_file": str(token), "reviewer_ids": [12],
            "repository_id": 13, "allow_pr_submission": True}


@pytest.mark.parametrize("invalid", [
    {"owner_id": True}, {"owner_id": 12}, {"allow_author_self_review": True},
    {"token_file": "token"}, {"token": "inline"}, {"client_id": "client"},
    {"private_key_file": "/key"}, {"installation_id": 1}, {"auth": "custom"},
])
def test_pat_rejects_ambiguous_credentials_and_self_review(pat, invalid):
    with pytest.raises(ValueError):
        github_review.PatReview({**pat, **invalid})


def test_pat_cannot_become_an_app_or_a_reviewer_on_same_repository(tmp_path, pat):
    with pytest.raises(ValueError):
        github_review.GitHubReview(pat)
    config = tmp_path / "review.json"
    config.write_text(json.dumps({
        str(uuid4()): pat, str(uuid4()): {**pat, "owner_id": 14, "reviewer_ids": [11]},
    }))
    with pytest.raises(ValueError, match="owner"):
        github_review.load_github_reviews(str(config))


def test_pat_only_submits_bound_pull_and_polls_independent_review(tmp_path, pat, monkeypatch):
    context = SimpleNamespace(workflow_id=uuid4(), project=SimpleNamespace(
        id=uuid4(), git_remote="https://github.com/example/repo.git", git_branch="main"))
    config = tmp_path / "review.json"
    config.write_text(json.dumps({str(context.workflow_id): pat}))
    integration = github_review.load_github_reviews(str(config))[context.workflow_id]
    evidence = {"branch": "feature/1", "commit": "a" * 40, "profile": "profile", "request_id": "request",
                "task_id": "TASK", "task_revision": 1, "manifest_revision": 1, "manifest_digest": "digest",
                "criteria": "Verify SHA"}
    target = review_branch("main", 1)
    repo = {"id": 13, "full_name": "example/repo"}
    pull = {"number": 1, "state": "open", "draft": False, "user": {"id": 11},
            "head": {"ref": evidence["branch"], "sha": evidence["commit"], "repo": repo},
            "base": {"ref": "main", "sha": "b" * 40, "repo": repo}}
    reviews, writes, checks = [], [], []
    owner = 11
    client_factory = httpx.Client
    token = tmp_path / "token"

    def github(request):
        assert request.url.host == "api.github.com"
        assert request.headers["Authorization"] == "Bearer " + token.read_text().strip()
        path = request.url.path
        if request.method != "GET":
            assert request.method == "POST" and path == "/repos/example/repo/pulls" and checks
            writes.append(json.loads(request.content))
            return httpx.Response(201, json=pull)
        if path == "/user":
            return httpx.Response(200, json={"id": owner})
        if path == "/repos/example/repo":
            return httpx.Response(200, json=repo)
        for ref in (pull["head"], pull["base"]):
            if path == "/repos/example/repo/git/ref/heads/" + ref["ref"]:
                return httpx.Response(200, json={"ref": "refs/heads/" + ref["ref"],
                                                "object": {"type": "commit", "sha": ref["sha"]}})
        if path == "/repos/example/repo/pulls":
            return httpx.Response(200, json=[])
        if path == "/repos/example/repo/pulls/1":
            return httpx.Response(200, json=pull)
        assert path == "/repos/example/repo/pulls/1/reviews"
        return httpx.Response(200, json=reviews)

    monkeypatch.setattr(github_review.httpx, "Client",
                        lambda **kwargs: client_factory(transport=httpx.MockTransport(github), **kwargs))
    readonly = github_review.PatReview({**pat, "allow_pr_submission": False})
    with pytest.raises(ValueError, match="unavailable"):
        readonly.submit(context, evidence, target, lambda: None)
    owner = 12
    with pytest.raises(ValueError, match="account"):
        integration.submit(context, evidence, target, lambda: None)
    owner = 11
    repo["id"] = 14
    with pytest.raises(ValueError, match="repository"):
        integration.submit(context, evidence, target, lambda: None)
    repo["id"] = 13
    with pytest.raises(ValueError, match="preflight"):
        integration.submit(context, {**evidence, "commit": "c" * 40}, target, lambda: None)
    assert not writes
    pending = integration.submit(context, evidence, target, lambda: checks.append(True))
    assert pending["status"] == "pending" and len(writes) == 1 and len(checks) == 2
    assert writes[0]["head"] == evidence["branch"] and writes[0]["base"] == target.name
    token.write_text("github_pat_" + "z" * 40)
    decision = {"id": 2, "state": "APPROVED", "body": pending["review_marker"], "commit_id": evidence["commit"]}
    reviews.append({**decision, "user": {"id": 11}})
    assert readonly.read(context, 1, evidence, review_branch=target)["status"] == "pending"
    reviews.append({**decision, "user": {"id": 12}})
    assert readonly.read(context, 1, evidence, review_branch=target)["status"] == "approved"
    token.write_text("ghp_classic")
    with pytest.raises(ValueError, match="fine-grained") as refused:
        readonly.read(context, 1, evidence)
    assert token.read_text() not in str(refused.value) and len(writes) == 1
