import httpx

from tests.conftest import TOKEN

INIT = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "t", "version": "0"}},
}
HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _post(url, auth=None):
    h = dict(HDRS)
    if auth is not None:
        h["Authorization"] = auth
    return httpx.post(url + "/mcp", json=INIT, headers=h, timeout=5)


def test_missing_token_rejected(server_url):
    assert _post(server_url).status_code == 401


def test_wrong_token_rejected(server_url):
    assert _post(server_url, "Bearer sai-token").status_code == 401


def test_wrong_scheme_rejected(server_url):
    assert _post(server_url, f"Basic {TOKEN}").status_code == 401


def test_bearer_without_token_rejected(server_url):
    assert _post(server_url, "Bearer").status_code == 401


def test_correct_token_accepted(server_url):
    assert _post(server_url, f"Bearer {TOKEN}").status_code == 200


def test_middleware_refuses_empty_token():
    import pytest
    from modules.access.interface.auth import BearerAuthMiddleware
    with pytest.raises(ValueError):
        BearerAuthMiddleware(lambda *a: None, "")


def test_token_compared_with_compare_digest(monkeypatch):
    from modules.access.interface import auth
    calls = []
    real = auth.hmac.compare_digest
    monkeypatch.setattr(auth.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    m = auth.BearerAuthMiddleware(lambda *a: None, "tok")
    assert m._authorized({"headers": [(b"authorization", b"Bearer tok")]})
    assert not m._authorized({"headers": [(b"authorization", b"Bearer nope")]})
    assert len(calls) == 2
