import json

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import github_app_git
from github_app_git import GitHubAppGit, GitHubGitError


@pytest.fixture
def app(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "github.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    return GitHubAppGit({"client_id": "Iv1.test", "installation_id": 101, "private_key_file": str(pem)})


@pytest.mark.parametrize(("installed", "contents", "granted_repo", "expected"), [
    (101, "read", "example/Umbraco", "token"),
    (101, "read", "example/other", "github_app_unexpected_token_scope"),
    (101, None, None, "github_app_contents_permission_required"),
    (102, "read", None, "anonymous"),
    (None, None, None, "anonymous"),
])
def test_git_connection_requests_one_read_only_repository(monkeypatch, app, installed, contents, granted_repo, expected):
    paths = []

    def github(request):
        assert request.url.host == "api.github.com"
        assert request.headers["Authorization"].startswith("Bearer ey")
        paths.append(request.url.path)
        if request.method == "GET":
            if installed is None:
                return httpx.Response(404)
            permissions = {"contents": contents} if contents else {}
            return httpx.Response(200, json={"id": installed, "permissions": permissions})
        assert json.loads(request.content) == {"repositories": ["umbraco"], "permissions": {"contents": "read"}}
        return httpx.Response(201, json={"token": "fixture-app-token", "permissions": {"contents": "read"},
                                         "repositories": [{"full_name": granted_repo}]})

    client = httpx.Client
    monkeypatch.setattr(github_app_git.httpx, "Client", lambda **kw: client(
        transport=httpx.MockTransport(github), **kw))
    assert app.resolve("https://elsewhere.test/example/umbraco.git") is None
    assert app.resolve("https://github.com/example/umbraco.git?other=repo") is None
    assert not paths
    remote = "https://github.com/Example/Umbraco.git"
    if expected.startswith("github_app"):
        with pytest.raises(GitHubGitError, match=expected):
            app.resolve(remote)
    else:
        result = app.resolve(remote)
        if expected == "anonymous":
            assert result is None
        else:
            assert (result.host, result.username, result.secret.reveal()) == (
                "github.com", "x-access-token", "fixture-app-token")
            assert "fixture-app-token" not in repr(result)
    assert paths[0] == "/repos/example/umbraco/installation"
    assert paths[1:] == (["/app/installations/101/access_tokens"] if granted_repo else [])
