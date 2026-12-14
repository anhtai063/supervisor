import base64
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from modules.verification.infrastructure import github_review
from modules.project.testing.registration import review_branch

HEAD = "a" * 40
BASE = "b" * 40


def test_github_review_binds_provider_task_base_and_reviewer(monkeypatch, tmp_path):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "test.pem"
    pem.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    integration = github_review.GitHubReview({
        "client_id": "Iv1.test", "installation_id": 101, "repository_id": 202,
        "reviewer_ids": [300, 301], "private_key_file": str(pem),
    })
    project = SimpleNamespace(id=uuid4(), git_remote="https://github.com/example/supervisor.git", git_branch="main")
    context = SimpleNamespace(project=project, workflow_id=uuid4())
    pull = {
        "number": 3, "state": "open", "draft": False, "user": {"id": 301},
        "head": {"ref": "feature/TASK-1", "sha": HEAD, "repo": {"id": 202, "full_name": "example/supervisor"}},
        "base": {"ref": "main", "sha": BASE, "repo": {"id": 202, "full_name": "example/supervisor"}},
    }
    evidence = {
        "branch": "feature/TASK-1", "commit": HEAD, "request_id": "request-1", "profile": "profile",
        "task_id": "TASK-1", "task_revision": 1, "manifest_revision": 2, "manifest_digest": "manifest",
        "criteria": "Review the supplied source code.",
    }
    reviews = []
    token_requests = []
    real_client = httpx.Client
    base_after_reviews = None

    def github(request):
        assert request.url.host == "api.github.com"
        auth = request.headers["Authorization"].removeprefix("Bearer ")
        path = request.url.path
        if path == "/app/installations/101/access_tokens":
            token_requests.append(json.loads(request.content))
            header, claim, signature = auth.split(".")
            private.public_key().verify(
                base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
                f"{header}.{claim}".encode(), padding.PKCS1v15(), hashes.SHA256(),
            )
            return httpx.Response(201, json={"token": "fixture-token"})
        assert request.method == "GET" and auth == "fixture-token"
        if path == "/repos/example/supervisor/pulls/3":
            return httpx.Response(200, json=pull)
        assert path == "/repos/example/supervisor/pulls/3/reviews"
        if base_after_reviews is not None:
            pull["base"]["ref"] = base_after_reviews
        return httpx.Response(200, json=reviews)

    monkeypatch.setattr(github_review.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(github), **kwargs))
    pending = integration.read(context, 3, evidence)
    assert pending["status"] == "pending"
    assert "review_branch_revision" not in pending
    assert pending["diff_url"].endswith(f"{BASE}...{HEAD}")
    review = {"id": 55, "state": "APPROVED", "user": {"id": 300}, "commit_id": HEAD,
              "body": f"Reviewed\n{pending['review_marker']}"}
    reviews.extend([{**review, "id": 54, "user": {"id": 301}, "state": "CHANGES_REQUESTED"}, review])
    approved = integration.read(context, 3, evidence)
    assert approved["status"] == "approved" and len(approved["reviews"]) == 1
    first_configured = integration.read(context, 3, evidence, review_branch=review_branch("main", 1))
    assert first_configured["status"] == "pending"
    assert first_configured["review_marker"] != approved["review_marker"]
    assert integration.read(context, 3, {**evidence, "task_revision": 2})["status"] == "pending"
    reviews.append({**review, "id": 56, "state": "CHANGES_REQUESTED"})
    assert integration.read(context, 3, evidence)["status"] == "changes_requested"
    reviews.append({**review, "id": 57, "state": "DISMISSED"})
    assert integration.read(context, 3, evidence)["status"] == "pending"
    reviews.pop()
    pull["base"]["sha"] = "c" * 40
    assert integration.read(context, 3, evidence)["status"] == "pending"
    pull["head"]["sha"] = "d" * 40
    with pytest.raises(ValueError, match="matching preflight"):
        integration.read(context, 3, evidence)
    pull["head"]["repo"] = {"id": 9, "full_name": "fork/supervisor"}
    with pytest.raises(ValueError, match="configured review scope"):
        integration.read(context, 3, evidence)
    pull["head"].update(sha=HEAD, repo={"id": 202, "full_name": "example/supervisor"})
    solo_marker = integration.read(context, 3, evidence)["review_marker"]
    author_review = {**review, "id": 60, "state": "COMMENTED", "user": {"id": 301}, "body": solo_marker}
    reviews[:] = [author_review]
    assert integration.read(context, 3, evidence)["status"] == "pending"
    integration.allow_author_self_review = True
    assert integration.read(context, 3, evidence)["status"] == "self_reviewed"
    integration.reviewer_ids = frozenset({300})
    assert integration.read(context, 3, evidence)["status"] == "pending"
    integration.reviewer_ids = frozenset({300, 301})
    current_marker = integration.read(context, 3, evidence)["review_marker"]
    reviews.append({**review, "id": 61, "state": "CHANGES_REQUESTED", "body": current_marker})
    assert integration.read(context, 3, evidence)["status"] == "changes_requested"
    release_review = review_branch("release/review", 1)
    with pytest.raises(ValueError, match="configured review scope"):
        integration.read(context, 3, evidence, review_branch=release_review)
    pull["base"]["ref"] = release_review.name
    with pytest.raises(ValueError, match="configured review scope"):
        integration.read(context, 3, evidence)
    configured = integration.read(context, 3, evidence, review_branch=release_review)
    assert configured["target_branch"] == release_review.name
    assert configured["review_branch_revision"] == 1
    reviews[:] = [{**review, "body": configured["review_marker"]}]
    assert integration.read(context, 3, evidence, review_branch=release_review)["status"] == "approved"
    after_switch_back = integration.read(context, 3, evidence, review_branch=review_branch(release_review.name, 3))
    assert after_switch_back["status"] == "pending"
    assert after_switch_back["review_marker"] != configured["review_marker"]
    base_after_reviews = "main"
    with pytest.raises(ValueError, match="configured review scope"):
        integration.read(context, 3, evidence, review_branch=release_review)
    assert token_requests == [{"repository_ids": [202], "permissions": {"pull_requests": "read"}}]


def test_submit_reconciles_lost_response_and_reuses_pull_after_new_head(monkeypatch, tmp_path):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "test.pem"
    pem.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    integration = github_review.GitHubReview({
        "client_id": "Iv1.test", "installation_id": 101, "repository_id": 202,
        "reviewer_ids": [300], "private_key_file": str(pem), "allow_pr_submission": True,
    })
    project = SimpleNamespace(id=uuid4(), git_remote="https://github.com/example/supervisor.git", git_branch="main")
    context = SimpleNamespace(project=project, workflow_id=uuid4())
    branch, target = "feature/TASK-1", review_branch("review", 1)
    gh_repo = {"id": 202, "full_name": "example/supervisor"}
    evidence = {
        "branch": branch, "commit": HEAD, "request_id": "request-1", "profile": "profile",
        "task_id": "TASK-1", "task_revision": 1, "manifest_revision": 2, "manifest_digest": "manifest",
        "criteria": "Review the supplied source code.",
    }
    pull = {
        "number": 3, "state": "open", "draft": False, "user": {"id": 301},
        "head": {"ref": branch, "sha": HEAD, "repo": gh_repo},
        "base": {"ref": target.name, "sha": BASE, "repo": gh_repo},
    }
    created = []
    grants = []
    real_client = httpx.Client

    def github(request):
        path = request.url.path
        if path.endswith("/access_tokens"):
            grant = json.loads(request.content)
            assert grant["repository_ids"] == [202]
            grants.append(grant["permissions"])
            return httpx.Response(201, json={"token": "fixture"})
        if path.endswith("/git/ref/heads/" + branch):
            return httpx.Response(200, json={"ref": "refs/heads/" + branch,
                                              "object": {"type": "commit", "sha": pull["head"]["sha"]}})
        if path.endswith("/git/ref/heads/" + target.name):
            return httpx.Response(200, json={"ref": "refs/heads/" + target.name,
                                              "object": {"type": "commit", "sha": BASE}})
        if path == "/repos/example/supervisor":
            return httpx.Response(200, json=gh_repo)
        if path.endswith("/pulls") and request.method == "POST":
            created.append(json.loads(request.content))
            raise httpx.ReadTimeout("lost create response", request=request)
        if path.endswith("/pulls"):
            assert request.url.params["base"] == target.name
            return httpx.Response(200, json=[pull] if created else [])
        if path.endswith("/pulls/3"):
            return httpx.Response(200, json=pull)
        assert path.endswith("/pulls/3/reviews")
        return httpx.Response(200, json=[])

    monkeypatch.setattr(github_review.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(github), **kwargs))
    first = integration.submit(context, evidence, target, lambda: None)
    assert first["pull_number"] == 3 and first["head_sha"] == HEAD
    assert len(created) == 1 and created[0]["base"] == target.name
    assert grants == [{"pull_requests": "write", "contents": "read"}, {"pull_requests": "read"}]
    pull["head"]["sha"] = "c" * 40
    with pytest.raises(ValueError, match="source branch tip"):
        integration.submit(context, evidence, target, lambda: None)
    changed = integration.submit(context, {**evidence, "commit": "c" * 40}, target, lambda: None)
    assert changed["pull_number"] == 3 and changed["review_marker"] != first["review_marker"]
    assert len(created) == 1
