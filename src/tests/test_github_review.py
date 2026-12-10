import base64
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import github_review

HEAD = "a" * 40
BASE = "b" * 40


@pytest.mark.parametrize("configured_target", [False, True])
def test_github_review_binds_provider_task_base_and_reviewer(monkeypatch, tmp_path, configured_target):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "test.pem"
    pem.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    config = {
        "client_id": "Iv1.test", "installation_id": 101, "repository_id": 202,
        "reviewer_ids": [300, 301], "private_key_file": str(pem),
    }
    report_branch = "codex/umbraco-canary-a" if configured_target else "main"
    if configured_target:
        config["target_branch"] = "main"
    integration = github_review.GitHubReview(config)
    project = SimpleNamespace(id=uuid4(), git_remote="https://github.com/example/supervisor.git",
                              git_branch=report_branch)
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
        return httpx.Response(200, json=reviews)

    monkeypatch.setattr(github_review.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(github), **kwargs))
    pending = integration.read(context, 3, evidence)
    assert pending["status"] == "pending"
    assert pending["target_branch"] == "main"
    pull["base"]["ref"] = "codex/umbraco-canary-a"
    with pytest.raises(ValueError, match="configured review scope"):
        integration.read(context, 3, evidence)
    pull["base"]["ref"] = "main"
    assert project.git_branch == report_branch
    assert pending["diff_url"].endswith(f"{BASE}...{HEAD}")
    review = {"id": 55, "state": "APPROVED", "user": {"id": 300}, "commit_id": HEAD,
              "body": f"Reviewed\n{pending['review_marker']}"}
    reviews.extend([{**review, "id": 54, "user": {"id": 301}, "state": "CHANGES_REQUESTED"}, review])
    approved = integration.read(context, 3, evidence)
    assert approved["status"] == "approved" and len(approved["reviews"]) == 1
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
    assert token_requests == [{"repository_ids": [202], "permissions": {"pull_requests": "read"}}]


@pytest.mark.parametrize("target", [None, 42, "", "HEAD", "main ", "release/../main", "release//main"])
def test_invalid_review_target_branch_fails_at_configuration_load(target):
    with pytest.raises(ValueError, match="invalid GitHub review target_branch"):
        github_review.GitHubReview({
            "client_id": "Iv1.test", "installation_id": 101, "repository_id": 202,
            "reviewer_ids": [300], "target_branch": target,
        })
