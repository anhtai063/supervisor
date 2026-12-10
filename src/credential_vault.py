"""Project-scoped Git credential vault (MP-20-02 slice 1).

Secrets are encrypted with AES-256-GCM; the key ring comes from the environment, never from the database.
The ciphertext is bound (as AAD) to its project, host, id and version, so a row copied to another project
or host cannot be decrypted. Nothing here returns a stored secret to the management API: `list_credentials`
returns metadata only, and `resolve` is for trusted server-side Git fetch code, which gets a `Secret`
that prints as [REDACTED]. Functions take an open psycopg connection and run in its transaction; the
caller commits. Every store, rotate, revoke and use is written to `management_audit`.
"""
from __future__ import annotations

import base64
import binascii
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENV_KEYS = "SUPERVISOR_VAULT_KEYS"
_NONCE = 12
_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
_HOST = re.compile(r"[a-z0-9]([a-z0-9.-]{0,253}[a-z0-9])?")
_USERNAME = re.compile(r"[A-Za-z0-9._@-]{1,128}")
_SECRET = re.compile(r"[\x21-\x7e]{8,1024}")  # printable ASCII, no whitespace or control characters


class VaultError(ValueError):
    """A rejected vault operation; the message is safe to show to an administrator."""


class Secret:
    """Holds a secret value. It never appears in repr/str, logs, tracebacks or pickles."""
    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "[REDACTED]"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("a Secret cannot be serialized")


@dataclass(frozen=True)
class GitAuth:
    host: str
    username: str
    secret: Secret
    credential_id: UUID | None = None

    def __repr__(self) -> str:
        return f"GitAuth(host={self.host!r}, username={self.username!r}, secret=[REDACTED])"


class Keyring:
    """Master keys by id. The first entry encrypts new data; all entries decrypt (rotation window)."""

    def __init__(self, keys: dict[str, bytes], current: str):
        if current not in keys or any(not _KEY_ID.fullmatch(k) or len(v) != 32 for k, v in keys.items()):
            raise VaultError("invalid vault key ring")
        self._keys, self.current = dict(keys), current

    @classmethod
    def from_env(cls, value: str | None = None) -> "Keyring":
        """Parse `id:base64key[,id:base64key...]` (each key 32 random bytes); the first id is current."""
        text = os.environ.get(ENV_KEYS, "") if value is None else value
        keys: dict[str, bytes] = {}
        current = None
        for part in filter(None, (p.strip() for p in text.split(","))):
            key_id, _, encoded = part.partition(":")
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                raise VaultError("invalid vault key ring") from None
            if not _KEY_ID.fullmatch(key_id) or len(raw) != 32 or key_id in keys:
                raise VaultError("invalid vault key ring")
            keys[key_id] = raw
            current = current or key_id
        if current is None:
            raise VaultError("vault key is not configured")
        return cls(keys, current)

    def encrypt(self, aad: bytes, plaintext: str) -> tuple[str, bytes]:
        nonce = os.urandom(_NONCE)
        return self.current, nonce + AESGCM(self._keys[self.current]).encrypt(nonce, plaintext.encode("ascii"), aad)

    def decrypt(self, key_id: str, aad: bytes, blob: bytes) -> str:
        key = self._keys.get(key_id)
        if key is None or len(blob) < _NONCE + 16:
            raise VaultError("credential cannot be decrypted")
        try:
            return AESGCM(key).decrypt(bytes(blob[:_NONCE]), bytes(blob[_NONCE:]), aad).decode("ascii")
        except (InvalidTag, UnicodeDecodeError):
            raise VaultError("credential cannot be decrypted") from None


def new_key_entry(key_id: str) -> str:
    """A fresh `id:base64key` entry for SUPERVISOR_VAULT_KEYS (prints a secret: run it on the host only)."""
    if not _KEY_ID.fullmatch(key_id):
        raise VaultError("invalid key id")
    return key_id + ":" + base64.b64encode(os.urandom(32)).decode("ascii")


def _aad(project_id: UUID, credential_id: UUID, host: str, version: int) -> bytes:
    return f"git-credential|{project_id}|{credential_id}|{host}|{version}".encode("ascii")


def normalize_host(host) -> str:
    name = host.strip().lower() if isinstance(host, str) else ""
    if not _HOST.fullmatch(name) or ".." in name:
        raise VaultError("invalid Git host")
    return name


def _username(value) -> str:
    if not isinstance(value, str) or not _USERNAME.fullmatch(value):
        raise VaultError("invalid Git username")
    return value


def _secret(value) -> str:
    if not isinstance(value, str) or not _SECRET.fullmatch(value):
        raise VaultError("invalid credential: 8-1024 printable characters without spaces")
    return value


def host_of_remote(remote) -> str:
    """Host of an HTTPS remote without embedded credentials, else VaultError."""
    url = urlsplit(remote) if isinstance(remote, str) else None
    if url is None or url.scheme != "https" or not url.hostname or url.username or url.password or url.port not in (None, 443):
        raise VaultError("use an HTTPS Git URL without credentials")
    return normalize_host(url.hostname)


def _audit(db, action: str, project_id: UUID, actor: UUID | None, actor_role: str | None) -> None:
    db.execute("INSERT INTO management_audit(action, project_id, actor_role, actor_id) VALUES (%s,%s,%s,%s)",
               (action, project_id, actor_role, actor))


def _lock(db, project_id: UUID) -> None:
    if not db.execute("SELECT 1 FROM projects WHERE id=%s FOR SHARE", (project_id,)).fetchone():
        raise VaultError("project not found")
    db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("git-credential:" + str(project_id),))


def store(db, keyring: Keyring, project_id: UUID, host, username, secret, actor: UUID | None = None,
          actor_role: str | None = None) -> UUID:
    from psycopg.errors import UniqueViolation
    host, username, secret = normalize_host(host), _username(username), _secret(secret)
    _lock(db, project_id)
    ident = uuid4()
    key_id, blob = keyring.encrypt(_aad(project_id, ident, host, 1), secret)
    try:
        with db.transaction():
            db.execute("INSERT INTO git_credentials(id, project_id, host, username, ciphertext, key_id, created_by) "
                       "VALUES (%s,%s,%s,%s,%s,%s,%s)", (ident, project_id, host, username, blob, key_id, actor))
    except UniqueViolation:
        raise VaultError("an active credential for this host exists; rotate or revoke it") from None
    _audit(db, "git_credential_store", project_id, actor, actor_role)
    return ident


def rotate(db, keyring: Keyring, project_id: UUID, credential_id: UUID, secret, username=None,
           actor: UUID | None = None, actor_role: str | None = None) -> None:
    secret = _secret(secret)
    _lock(db, project_id)
    row = db.execute("SELECT host, username, version FROM git_credentials WHERE id=%s AND project_id=%s AND revoked_at IS NULL FOR UPDATE",
                     (credential_id, project_id)).fetchone()
    if not row:
        raise VaultError("credential not found")
    host, old_username, version = row
    version += 1
    key_id, blob = keyring.encrypt(_aad(project_id, credential_id, host, version), secret)
    db.execute("UPDATE git_credentials SET ciphertext=%s, key_id=%s, version=%s, username=%s, rotated_at=now() WHERE id=%s",
               (blob, key_id, version, old_username if username is None else _username(username), credential_id))
    _audit(db, "git_credential_rotate", project_id, actor, actor_role)


def revoke(db, project_id: UUID, credential_id: UUID, actor: UUID | None = None, actor_role: str | None = None) -> None:
    _lock(db, project_id)
    row = db.execute("UPDATE git_credentials SET revoked_at=now(), revoked_by=%s, ciphertext=''::bytea "
                     "WHERE id=%s AND project_id=%s AND revoked_at IS NULL RETURNING id", (actor, credential_id, project_id)).fetchone()
    if not row:
        raise VaultError("credential not found")
    _audit(db, "git_credential_revoke", project_id, actor, actor_role)


def list_credentials(db, project_id: UUID) -> list[dict]:
    """Metadata only: the ciphertext column is never selected."""
    rows = db.execute("SELECT id, host, username, version, created_at, rotated_at, revoked_at FROM git_credentials "
                      "WHERE project_id=%s ORDER BY created_at DESC", (project_id,)).fetchall()
    return [{"id": str(i), "host": h, "username": u, "version": v, "created_at": str(c),
             "rotated_at": str(r) if r else None, "revoked": x is not None} for i, h, u, v, c, r, x in rows]


def resolve(db, keyring: Keyring, project_id: UUID, remote, actor: UUID | None = None,
            actor_role: str | None = None) -> GitAuth | None:
    """The project's active credential for the remote's host, or None. For trusted server-side fetch only."""
    host = host_of_remote(remote)
    row = db.execute("SELECT id, username, ciphertext, key_id, version FROM git_credentials "
                     "WHERE project_id=%s AND host=%s AND revoked_at IS NULL", (project_id, host)).fetchone()
    if not row:
        return None
    ident, username, blob, key_id, version = row
    secret = keyring.decrypt(key_id, _aad(project_id, ident, host, version), blob)
    _audit(db, "git_credential_use", project_id, actor, actor_role)
    return GitAuth(host, username, Secret(secret), ident)


def reencrypt_all(db, keyring: Keyring) -> int:
    """After adding a new current key, move every active credential onto it. Returns the number moved."""
    moved = 0
    for ident, project_id, host, blob, key_id, version in db.execute(
            "SELECT id, project_id, host, ciphertext, key_id, version FROM git_credentials "
            "WHERE revoked_at IS NULL AND key_id<>%s FOR UPDATE", (keyring.current,)).fetchall():
        aad = _aad(project_id, ident, host, version)
        new_id, new_blob = keyring.encrypt(aad, keyring.decrypt(key_id, aad, blob))
        db.execute("UPDATE git_credentials SET ciphertext=%s, key_id=%s WHERE id=%s", (new_blob, new_id, ident))
        moved += 1
    return moved


def git_env(auth: GitAuth) -> dict[str, str]:
    """Environment for a trusted `git` process: an Authorization header scoped to the credential's host, via
    GIT_CONFIG_COUNT (git >= 2.31). The secret is not placed in argv, the URL or any file. Never pass this
    environment to build, test or other untrusted execution."""
    token = base64.b64encode(f"{auth.username}:{auth.secret.reveal()}".encode("ascii")).decode("ascii")
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.https://{auth.host}/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {token}"}


def redact(text: str, auth: GitAuth | None) -> str:
    """Remove the secret and its Basic-auth encodings from diagnostics before they are stored or shown."""
    if not auth or not isinstance(text, str):
        return text
    secret = auth.secret.reveal()
    basic = base64.b64encode(f"{auth.username}:{secret}".encode("ascii")).decode("ascii")
    for value in (basic, secret, base64.b64encode(secret.encode("ascii")).decode("ascii")):
        text = text.replace(value, "[REDACTED]")
    return re.sub(r"(?i)(authorization:\s*(?:basic|bearer)\s+)\S+", r"\1[REDACTED]", text)
