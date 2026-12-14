import base64
import hashlib
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from modules.bootstrap.interface import management
from modules.bootstrap.interface.change_review import CALLBACK, ENDPOINT, register_routes
from modules.bootstrap.interface.management import COOKIE
from modules.verification.application.change_review import ChangeReview
from modules.verification.infrastructure.change_review import GitHubUserReview


ORIGIN = "https://supervisor.test"
MARKER = "<!-- supervisor-review: " + "e" * 64 + " -->"


@pytest.fixture
def flow(monkeypatch):
    project, workflow = uuid4(), uuid4()
    stored = {
        "pull_number": 31, "pull_url": "https://github.com/org/repo/pull/31",
        "review_marker": MARKER, "head_sha": "a" * 40, "base_sha": "b" * 40,
        "task_id": "TASK", "manifest_revision": 4, "repository_id": 55, "status": "pending",
        "branch": "task/feature", "target_branch": "review",
    }
    registration = SimpleNamespace(id=project)
    state = SimpleNamespace(
        current=dict(stored, reviews=[]), author=2, user=3, stopped=False, published=[], code_challenge=None,
        selection=dict(project_id=str(project), workflow_id=str(workflow), request_id="review-1", marker=MARKER),
    )

    def evidence(scope, request, task, revision):
        if state.stopped:
            raise ValueError("STOP")
        assert scope.project == registration and (request, task, revision) == ("review-1", "TASK", 4)
        return {"commit": stored["head_sha"]}

    submissions = SimpleNamespace(
        registry=SimpleNamespace(
            get_workflow=lambda p, w: registration if (p, w) == (project, workflow) else None,
            get_review_branch=lambda p: "review",
        ),
        integrations={workflow: SimpleNamespace(
            read=lambda *args, **kwargs: state.current.copy(), client_id="Iv1.test", reviewer_ids={2, 3},
        )},
        preflight=SimpleNamespace(review_evidence=evidence, queue=SimpleNamespace(
            submission_status=lambda key: {"status": "finished", "review": {"status": "ready", "context": stored}},
        )),
    )

    def exchange(url, **kwargs):
        assert url == "https://github.com/login/oauth/access_token"
        data = kwargs["data"]
        assert data["client_secret"] == "test-secret" and data["code"] == "temporary-code"
        assert data["redirect_uri"] == ORIGIN + CALLBACK
        digest = hashlib.sha256(data["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == state.code_challenge
        return httpx.Response(200, request=httpx.Request("POST", url), json={"access_token": "ephemeral-token"})

    def github(method, url, **kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer ephemeral-token"
        assert url.startswith("https://api.github.com/")
        if url.endswith("/user"):
            result = {"type": "User", "id": state.user, "login": "reviewer"}
        elif url.endswith("/pulls/31"):
            result = {"user": {"id": state.author}, "number": 31, "state": "open", "draft": False,
                      "head": {"sha": stored["head_sha"], "repo": {"id": 55}},
                      "base": {"sha": stored["base_sha"], "repo": {"id": 55}}}
        elif "/git/ref/heads/" in url:
            branch = url.split("/git/ref/heads/")[1]
            sha = stored["head_sha"] if branch == "task/feature" else getattr(state, "base", stored["base_sha"])
            result = {"ref": "refs/heads/" + branch, "object": {"type": "commit", "sha": sha}}
        else:
            assert method == "POST" and url.endswith("/pulls/31/reviews")
            state.published.append(kwargs["json"])
            if getattr(state, "timeout", False):
                raise httpx.ReadTimeout("sensitive details")
            verdict = "approved" if kwargs["json"]["event"] == "APPROVE" else "changes_requested"
            state.current.update(status=verdict, reviews=[{"review_id": 42, "reviewer_id": state.user, "state": verdict}])
            result = {"id": 42}
        return httpx.Response(200, request=httpx.Request(method, url), json=result)

    monkeypatch.setattr(httpx, "post", exchange)
    monkeypatch.setattr(httpx, "request", github)
    service = ChangeReview(submissions, GitHubUserReview("test-secret", ORIGIN + CALLBACK), lambda p, w: [])
    app = Starlette()
    app.state.management_handler = lambda request, _: JSONResponse(
        {"role": "viewer" if request.session_token == "viewer" else "admin"})
    register_routes(app, service, ORIGIN)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        client.cookies.set(COOKIE, "valid")
        state.client = client
        state.post = lambda action, **changes: client.post(
            ENDPOINT, json={**state.selection, "action": action, **changes})
        yield state


def start(flow):
    response = flow.post("authorize")
    assert response.status_code == 200 and "HttpOnly" in response.headers["set-cookie"]
    query = parse_qs(urlsplit(response.json()["url"]).query)
    assert "test-secret" not in response.text
    assert query["code_challenge_method"] == ["S256"]
    flow.code_challenge = query["code_challenge"][0]
    flow.selection.update(state=query["state"][0])
    return {"state": query["state"][0], "code": "temporary-code"}


def login(flow):
    params = start(flow)
    callback = flow.client.get(CALLBACK, params=params)
    assert callback.status_code == 200 and "ephemeral-token" not in callback.text
    assert flow.client.get(CALLBACK, params=params).status_code == 403
    response = flow.post("identity")
    assert response.json() == {"user": {"id": flow.user, "login": "reviewer"}}


@pytest.mark.parametrize(("event", "status"), [("APPROVE", "approved"), ("REQUEST_CHANGES", "changes_requested")])
def test_binding_and_single_use(flow, event, status):
    assert flow.post("inspect").json()["status"] == "pending"
    login(flow)
    result = flow.post("decide", event=event, comment="Reviewed")
    assert result.json()["status"] == status
    assert "ephemeral-token" not in result.text
    assert flow.published == [{"commit_id": "a" * 40, "event": event, "body": "Reviewed\n\n" + MARKER}]
    assert flow.post("decide", event=event, comment="Reviewed").status_code == 409
    assert len(flow.published) == 1


def test_same_origin_session_and_browser_binding(flow):
    assert flow.client.post(ENDPOINT, json={}, headers={"Origin": "https://other.test"}).status_code == 403
    flow.client.cookies.set(COOKIE, "viewer")
    assert flow.post("authorize").status_code == 403
    flow.client.cookies.set(COOKIE, "valid")
    params = start(flow)
    flow.client.cookies.clear()
    assert flow.client.get(CALLBACK, params=params).status_code == 403


@pytest.mark.parametrize("change", ["session", "workflow", "request", "identity", "author", "stop", "marker", "body", "base"])
def test_reject_changed_or_unauthorized_context(flow, change):
    login(flow)
    if change == "session":
        flow.client.cookies.set(COOKIE, "different-admin")
    if change == "workflow":
        flow.selection.update(workflow_id=str(uuid4()))
    if change == "request":
        flow.selection.update(request_id="review-2")
    if change == "identity":
        flow.user = 2
    if change == "author":
        flow.author = flow.user
    if change == "stop":
        flow.stopped = True
    if change == "marker":
        flow.current.update(review_marker="different")
    if change == "base":
        flow.base = "c" * 40
    result = flow.post("decide", event="APPROVE", comment=MARKER if change == "body" else "")
    assert result.status_code == 409 and not flow.published


def test_disallowed_reviewer(flow):
    flow.user = 999
    assert flow.client.get(CALLBACK, params=start(flow)).status_code == 403
    assert flow.post("identity").status_code == 409


def test_lost_response_consumes_grant_and_redacts_errors(flow):
    login(flow)
    flow.timeout = True
    for _ in range(2):
        response = flow.post("decide", event="APPROVE", comment="")
        assert response.status_code == 409 and "sensitive details" not in response.text
    assert len(flow.published) == 1


@pytest.mark.parametrize("role", ["admin", "viewer"])
def test_management_exposes_feature_only_to_admin(monkeypatch, role):
    def build(**kwargs):
        return lambda request, _: JSONResponse({"role": role})

    monkeypatch.setattr(management, "build_management_handler", build)
    app = management.build_management("test", "secret", ORIGIN)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/admin/session").json() == {"role": role}
        register_routes(app, None, ORIGIN)
        response = client.get("/api/admin/session")
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json().get("change_review", False) == (role == "admin")


def test_expired_grant_cannot_publish(flow, monkeypatch):
    login(flow)
    # The callback and decision each require the same session and a live grant.
    from modules.bootstrap.interface import change_review
    monkeypatch.setattr(change_review, "TTL", 0)
    params = start(flow)
    assert flow.client.get(CALLBACK, params=params).status_code == 403
    assert flow.post("decide", event="APPROVE", comment="").status_code == 409
    assert not flow.published
