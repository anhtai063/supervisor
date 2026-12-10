"""GitHub App JWT signing shared by source review and Git connection."""
from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


def load_app_key(client_id: str, filename: str) -> rsa.RSAPrivateKey:
    if not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", client_id):
        raise ValueError("invalid GitHub App client ID")
    key_path = Path(filename)
    if not key_path.is_absolute():
        raise ValueError("GitHub App key path must be absolute")
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise ValueError("GitHub App requires an RSA private key of at least 2048 bits")
    return key


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def app_authorization(client_id: str, key: rsa.RSAPrivateKey) -> str:
    now = int(time.time())
    claims = json.dumps({"iat": now - 60, "exp": now + 480, "iss": client_id}).encode()
    unsigned = _encode(b'{"alg":"RS256","typ":"JWT"}') + "." + _encode(claims)
    signature = key.sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"Bearer {unsigned}.{_encode(signature)}"
