from hashlib import sha256

import httpx
import psycopg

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


def test_missing_token_rejected(mcp_target):
    assert _post(mcp_target.base).status_code == 401


def test_wrong_token_rejected(mcp_target):
    assert _post(mcp_target.base, "Bearer sai-token").status_code == 401


def test_wrong_scheme_rejected(mcp_target):
    assert _post(mcp_target.base, f"Basic {mcp_target.agent}").status_code == 401


def test_bearer_without_token_rejected(mcp_target):
    assert _post(mcp_target.base, "Bearer").status_code == 401


def test_correct_token_accepted(mcp_target):
    assert _post(mcp_target.base, f"Bearer {mcp_target.agent}").status_code == 200


def test_middleware_refuses_empty_token():
    import pytest
    from modules.access.interface.auth import BearerAuthMiddleware
    with pytest.raises(ValueError):
        BearerAuthMiddleware(lambda *a: None, authenticate_managed=None)


def test_token_lookup_uses_digest_and_honors_revocation(mcp_target, schema_dsn):
    token = mcp_target.agent
    with psycopg.connect(schema_dsn) as db:
        digest, = db.execute(
            "SELECT digest FROM project_tokens WHERE project_id=%s AND role='agent'", (mcp_target.project,)
        ).fetchone()
    assert digest == sha256(token.encode()).digest()
    assert mcp_target.registry.revoke_agent_token(mcp_target.project, token)
    assert _post(mcp_target.base, f"Bearer {token}").status_code == 401
