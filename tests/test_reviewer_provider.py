import json

import httpx
import pytest

from modules.access.infrastructure.reviewer_provider import Provider, ProviderError, connection_test, validate_url


@pytest.mark.parametrize("url", [
    "https://provider.example.test/v1",
    "http://192.0.2.10:20128/v1",
])
def test_provider_accepts_custom_origins_by_default(url):
    assert validate_url(url) == url


def test_provider_honors_explicit_operator_restriction():
    allowed = {"https://provider.example.test"}
    assert validate_url("https://provider.example.test/v1", allowed) == "https://provider.example.test/v1"
    with pytest.raises(ProviderError, match="API"):
        validate_url("http://192.0.2.10:20128/v1", allowed)


@pytest.fixture
def probe(monkeypatch):
    def run(content, content_type):
        def endpoint(request):
            payload = json.loads(request.content)
            assert request.url == "https://provider.example.test/v1/responses"
            assert payload["model"] == "model-id"
            assert payload["text"]["format"]["strict"] is True
            return httpx.Response(200, headers={"Content-Type": content_type}, content=content)

        client = httpx.Client
        with monkeypatch.context() as patch:
            patch.setattr(httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(endpoint), **kwargs))
            connection_test(Provider("https://provider.example.test/v1", "model-id", "test-cheap", None), "model-id")

    return run


def response(text='{"ok":true}', status="completed"):
    return {"status": status, "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}


def event(kind="response.completed", **fields):
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **fields})}\n\n"


def test_probe_accepts_json_and_sse_completed(probe):
    probe(json.dumps(response()), "application/json")
    stream = (": heartbeat\n\n" + event("response.output_text.delta", delta='{"ok":true}')
              + event(response=response()) + "data: [DONE]\n\n")
    probe(stream.replace("\n", "\r\n"), "text/event-stream; charset=utf-8")
    probe("data: " + json.dumps({"type": "response.completed", "response": response()}) + "\n\n",
          "text/event-stream")


@pytest.mark.parametrize("stream", [
    event("response.output_text.delta", delta='{"ok":true}'),
    event(response=response()).rstrip("\n"),
    event("response.incomplete", response=response(status="incomplete")),
    event("response.failed", response=response(status="failed")) + event(response=response()),
    event(response=response()) + event("error", message="private upstream detail"),
    event(response=response(status="incomplete")),
    event(response=response('{"ok":1}')),
    ": " + "x" * (64 * 1024) + "\n\n" + event(response=response()),
], ids=["delta-only", "missing-terminator", "incomplete", "failed-then-completed", "completion-then-error",
        "wrong-status", "wrong-schema", "oversized"])
def test_probe_rejects_invalid_or_truncated_sse_without_echoing_content(probe, stream):
    with pytest.raises(ProviderError) as failure:
        probe(stream, "text/event-stream")
    assert "private upstream detail" not in str(failure.value)


def test_management_provider_requires_admin_and_keeps_key_private(schema_dsn, monkeypatch):
    import psycopg
    from starlette.testclient import TestClient

    from modules.access.infrastructure import reviewer_provider
    from modules.access.infrastructure.credential_vault import Keyring, new_key_entry
    from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
    from modules.bootstrap.interface.management import build_management
    from tests.test_management_api import ADMIN, ORIGIN, VIEWER

    monkeypatch.setenv("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", "https://provider.example.test")
    migrate_postgres(schema_dsn)
    vault = Keyring.from_env(new_key_entry("test"))
    app = build_management(schema_dsn, ADMIN, ORIGIN, viewer_secret=VIEWER, vault_keys=vault)
    endpoint = "/api/admin/reviewer-provider"
    secret = "private-test-provider-key"
    calls = []
    def connection_test(provider, model):
        calls.append((model, provider.api_key.reveal()))

    monkeypatch.setattr(reviewer_provider, "connection_test", connection_test)
    data = {"base_url": "https://provider.example.test/v1", "strong_model": "strong-model",
            "cheap_model": "cheap-model", "api_key": secret}

    def client(host):
        return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}, client=(host, 50000))

    admin, viewer = client("203.0.113.1"), client("203.0.113.2")
    assert admin.get(endpoint).status_code == 401
    assert viewer.post("/api/admin/login", json={"secret": VIEWER}).status_code == 200
    assert viewer.get(endpoint).status_code == 403
    assert viewer.post(endpoint, json=data).status_code == 403
    assert not calls
    assert admin.post("/api/admin/login", json={"secret": ADMIN}).status_code == 200
    saved = admin.post(endpoint, json=data)
    assert saved.status_code == 200
    assert calls == [("strong-model", secret), ("cheap-model", secret)]
    current = admin.get(endpoint)
    assert current.json() == saved.json()
    assert current.json()["has_api_key"]
    assert secret not in saved.text and secret not in current.text
    with psycopg.connect(schema_dsn) as db:
        row = reviewer_provider.load_row(db)
        assert secret.encode() not in bytes(row[4])
        assert reviewer_provider.load_key(row, vault).reveal() == secret
