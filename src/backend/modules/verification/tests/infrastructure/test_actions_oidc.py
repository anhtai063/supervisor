import base64
import json

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from modules.verification.infrastructure import actions_oidc


def encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def oidc(monkeypatch, signing_key):
    calls = []
    numbers = signing_key.public_key().public_numbers()
    key = dict(kty="RSA", kid="key", use="sig", alg="RS256",
               n=encode(numbers.n.to_bytes(256, "big")), e="AQAB")

    def get(url, **options):
        assert url == "https://token.actions.githubusercontent.com/.well-known/jwks"
        assert options == dict(trust_env=False, follow_redirects=False, timeout=5)
        calls.append(url)
        return httpx.Response(200, request=httpx.Request("GET", url), json={"keys": [key]})

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(actions_oidc.time, "time", lambda: 1000)
    claims = dict(
        iss="https://token.actions.githubusercontent.com", aud="supervisor", jti="token-1",
        iat=900, nbf=300, exp=1200, sub="repo:org/repo:environment:supervisor-merge",
        environment="supervisor-merge", ref="refs/heads/main", ref_type="branch", ref_protected="true",
        repository="org/repo", repository_id="123", repository_owner="org", repository_owner_id="7",
        runner_environment="github-hosted", run_id="36", run_attempt="1", event_name="schedule",
        workflow_ref="org/repo/.github/workflows/supervisor-merge.yml@refs/heads/main",
        sha="a" * 40, workflow_sha="a" * 40,
    )

    def sign(header=None, payload=None):
        meta = dict(alg="RS256", kid="key", typ="JWT", x5t="thumbprint")
        meta.update(header or {})
        body = payload if payload is not None else json.dumps(claims)
        data = encode(json.dumps(meta).encode()) + "." + encode(body.encode())
        return data + "." + encode(signing_key.sign(data.encode(), padding.PKCS1v15(), hashes.SHA256()))

    return actions_oidc.ActionsOIDC("supervisor"), sign, claims, calls


def test_signed_action_and_immutable_subject(oidc):
    verifier, sign, claims, calls = oidc
    assert verifier.verify(sign()) == claims
    claims.update(event_name="workflow_dispatch", sub="repo:org@7/repo@123:environment:supervisor-merge",
                  ref_protected=True)
    assert verifier.verify(sign()) == claims
    assert len(calls) == 1


@pytest.mark.parametrize("field,value", [
    ("iss", "https://example.org"), ("aud", "other"), ("aud", ["supervisor"]),
    ("nbf", 1001), ("iat", 1001), ("exp", 1000), ("exp", 1201), ("iat", True), ("jti", ""),
    ("run_attempt", "2"), ("run_id", 36), ("repository_owner", "another"),
    ("repository_id", "0"), ("repository_owner_id", 7), ("repository", "invalid"),
    ("sub", "repo:org@7/repo@125:environment:supervisor-merge"), ("environment", "test"),
    ("runner_environment", "self-hosted"), ("event_name", "pull_request_target"),
    ("ref", "refs/heads/dev"), ("ref_type", "tag"), ("ref_protected", "false"),
    ("ref_protected", 1), ("workflow_ref", "org/repo/.github/workflows/other.yml@refs/heads/main"),
    ("workflow_sha", "b" * 40), ("job_workflow_ref", "other/repo/workflow.yml@main"),
    ("job_workflow_sha", "b" * 40),
])
def test_mismatched_action_rejected(oidc, field, value):
    verifier, sign, claims, _ = oidc
    required = field in claims
    claims[field] = value
    with pytest.raises(ValueError):
        verifier.verify(sign())
    if required:
        del claims[field]
        with pytest.raises(ValueError):
            verifier.verify(sign())


def test_wrong_signature_key_header_and_duplicate_claims(oidc):
    verifier, sign, claims, calls = oidc
    header, payload, _ = sign().split(".")
    for token in (
        "bad", "a" * 16385, sign({"alg": "none"}), sign({"kid": "other"}),
        sign({"jku": "https://example.org"}), sign({"crit": ["test"]}),
        sign(payload='{"aud":"other",' + json.dumps(claims)[1:]),
        f"{header}.{payload}.AAAA",
    ):
        with pytest.raises(ValueError, match="invalid GitHub Actions identity"):
            verifier.verify(token)
    assert len(calls) == 1


def test_key_fetch_redirect_denied(oidc, monkeypatch):
    verifier, sign, _, _ = oidc
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(
        302, request=httpx.Request("GET", url), headers={"location": "https://example.org/keys"}))
    with pytest.raises(ValueError):
        verifier.verify(sign())
