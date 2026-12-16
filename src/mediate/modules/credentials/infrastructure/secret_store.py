"""Secret adapters for use inside the Mediate daemon only."""
import base64
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


@dataclass(frozen=True)
class SecretReference:
    project: UUID
    credential: UUID
    revision: int
    kind: str

    def __post_init__(self):
        if not isinstance(self.project, UUID) or not isinstance(self.credential, UUID):
            raise ValueError("expected UUID scope")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("invalid revision")
        if self.kind not in {"git_pat", "llm_api_key", "private_key"}:
            raise ValueError("unsupported secret kind")

    def identifier(self):
        return json.dumps([str(self.project), str(self.credential), self.revision, self.kind],
                          separators=(",", ":"))


class SecretStore(Protocol):
    def put(self, reference: SecretReference, value: bytes) -> None: ...
    def get(self, reference: SecretReference) -> bytes: ...
    def discard(self, reference: SecretReference) -> None: ...


class EncryptedLocalSecretStore:
    """The daemon supplies the external key and a private storage directory."""
    def __init__(self, path: Path, external_key: bytes):
        if len(external_key) != 32:
            raise ValueError("expected 256-bit external key")
        self._cipher = AESGCM(external_key)
        self.path = Path(path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS secrets(ref TEXT PRIMARY KEY, nonce BLOB NOT NULL UNIQUE, data BLOB NOT NULL)")

    def put(self, reference, value):
        if not isinstance(value, bytes) or not value:
            raise ValueError("expected nonempty secret bytes")
        identity = reference.identifier()
        nonce = os.urandom(12)
        data = self._cipher.encrypt(nonce, value, identity.encode())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO secrets VALUES(?,?,?)", (identity, nonce, data))

    def get(self, reference):
        identity = reference.identifier()
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT nonce,data FROM secrets WHERE ref=?", (identity,)).fetchone()
        if row is None:
            raise KeyError("unknown secret reference")
        return self._cipher.decrypt(row[0], row[1], identity.encode())

    def discard(self, reference):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM secrets WHERE ref=?", (reference.identifier(),))


class OSSecretStore:
    """Select an OS-backed provider explicitly; the daemon serializes updates."""
    def __init__(self, installation: UUID):
        import sys
        if not isinstance(installation, UUID):
            raise ValueError("expected installation UUID")
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring
            self.backend = WinVaultKeyring()
        elif sys.platform == "darwin":
            from keyring.backends.macOS import Keyring
            self.backend = Keyring()
        elif sys.platform.startswith("linux"):
            from keyring.backends.SecretService import Keyring
            self.backend = Keyring()
        else:
            raise ValueError("unsupported OS keychain")
        self.service = "Supervisor.Mediate." + str(installation)

    def put(self, reference, value):
        if not isinstance(value, bytes) or not value:
            raise ValueError("expected nonempty secret bytes")
        identifier = reference.identifier()
        if self.backend.get_password(self.service, identifier) is not None:
            raise ValueError("secret revision already exists")
        self.backend.set_password(self.service, identifier, base64.b64encode(value).decode("ascii"))

    def get(self, reference):
        encoded = self.backend.get_password(self.service, reference.identifier())
        if encoded is None:
            raise KeyError("unknown secret reference")
        return base64.b64decode(encoded, validate=True)

    def discard(self, reference):
        identifier = reference.identifier()
        if self.backend.get_password(self.service, identifier) is not None:
            self.backend.delete_password(self.service, identifier)
