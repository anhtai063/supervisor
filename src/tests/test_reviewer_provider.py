import json

import httpx
import pytest

from reviewer_provider import Provider, ProviderError, connection_test, validate_url


@pytest.mark.parametrize("url", [
    "https://provider.example.test/v1",
    "http://192.0.2.10:20128/v1",
])
def test_provider_accepts_custom_origins_by_default(monkeypatch, url):
    monkeypatch.delenv("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", raising=False)
    assert validate_url(url) == url


def test_provider_honors_explicit_operator_restriction(monkeypatch):
    monkeypatch.setenv("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", " https://provider.example.test , ")
    assert validate_url("https://provider.example.test/v1") == "https://provider.example.test/v1"
    with pytest.raises(ProviderError, match="API"):
        validate_url("http://192.0.2.10:20128/v1")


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
])
def test_probe_rejects_invalid_or_truncated_sse_without_echoing_content(probe, stream):
    with pytest.raises(ProviderError) as failure:
        probe(stream, "text/event-stream")
    assert "private upstream detail" not in str(failure.value)
