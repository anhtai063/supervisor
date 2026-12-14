"""Authenticate GitHub-hosted runs. Project scope and single use are checked by the caller."""
import base64
import json
import re
import threading
import time

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from modules.policy.domain.task_manifest import FULL_OID


_ISSUER = "https://token.actions.githubusercontent.com"
_KEYS = _ISSUER + "/.well-known/jwks"
_WORKFLOW = ".github/workflows/supervisor-merge.yml"
_ENVIRONMENT = "supervisor-merge"


def _decode(segment):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", segment):
        raise ValueError("invalid base64url")
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JWT field")
    return result


class ActionsOIDC:
    def __init__(self, audience):
        if not isinstance(audience, str) or not audience.strip():
            raise ValueError("missing Supervisor OIDC audience")
        self.audience = audience
        self._keys = {}
        self._expires = 0
        self._lock = threading.Lock()

    def _key(self, kid):
        # A caller-provided key ID cannot select a URL or force repeated refreshes.
        with self._lock:
            if time.monotonic() >= self._expires:
                response = httpx.get(_KEYS, follow_redirects=False, trust_env=False, timeout=5)
                keys = {}
                for jwk in response.raise_for_status().json()["keys"]:
                    if (jwk["kty"], jwk["use"], jwk["alg"]) != ("RSA", "sig", "RS256"):
                        continue
                    n = int.from_bytes(_decode(jwk["n"]), "big")
                    e = int.from_bytes(_decode(jwk["e"]), "big")
                    if n.bit_length() < 2048 or jwk["kid"] in keys:
                        raise ValueError("invalid signing key")
                    keys[jwk["kid"]] = rsa.RSAPublicNumbers(e, n).public_key()
                self._keys = keys
                self._expires = time.monotonic() + 300
            return self._keys[kid]

    def verify(self, token):
        try:
            if not isinstance(token, str) or len(token) > 16384:
                raise ValueError
            header, payload, signature = token.split(".")
            meta = json.loads(_decode(header).decode(), object_pairs_hook=_object)
            if (meta["alg"] != "RS256" or meta.get("typ", "JWT") != "JWT"
                    or set(meta) - {"alg", "kid", "typ", "x5t"}
                    or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", meta["kid"])):
                raise ValueError
            self._key(meta["kid"]).verify(_decode(signature), f"{header}.{payload}".encode("ascii"),
                                          padding.PKCS1v15(), hashes.SHA256())
            claims = json.loads(_decode(payload).decode(), object_pairs_hook=_object)
            self._check(claims)
            return claims
        except (ValueError, KeyError, TypeError, RecursionError, InvalidSignature, httpx.HTTPError):
            raise ValueError("invalid GitHub Actions identity") from None

    def _check(self, c):
        issued, valid, expires = c["iat"], c["nbf"], c["exp"]
        if (c["iss"] != _ISSUER or c["aud"] != self.audience
                or any(type(t) is not int for t in (issued, valid, expires))
                or not valid <= issued <= time.time() < expires <= issued + 300
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", c["jti"])):
            raise ValueError

        repo = c["repository"]
        if (not re.fullmatch(r"[a-zA-Z0-9][-a-zA-Z0-9]*/[a-zA-Z0-9_.-]+", repo)
                or any(not re.fullmatch(r"[1-9][0-9]{0,19}", c[k])
                       for k in ("repository_id", "repository_owner_id", "run_id"))):
            raise ValueError
        owner, name = repo.split("/")
        immutable = f"{owner}@{c['repository_owner_id']}/{name}@{c['repository_id']}"
        if (owner != c["repository_owner"] or name in (".", "..")
                or c["environment"] != _ENVIRONMENT
                or c["sub"] not in (f"repo:{repo}:environment:{_ENVIRONMENT}",
                                    f"repo:{immutable}:environment:{_ENVIRONMENT}")):
            raise ValueError

        ref = c["ref"]
        if (c["run_attempt"] != "1" or c["runner_environment"] != "github-hosted"
                or c["event_name"] not in ("schedule", "workflow_dispatch")
                or c["ref_type"] != "branch" or not re.fullmatch(r"refs/heads/[^\s@]+", ref)
                or not (c["ref_protected"] is True or c["ref_protected"] == "true")
                or not FULL_OID.fullmatch(c["sha"]) or c["sha"] != c["workflow_sha"]
                or c["workflow_ref"] != f"{repo}/{_WORKFLOW}@{ref}"
                or "job_workflow_ref" in c or "job_workflow_sha" in c):
            raise ValueError
