import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from mediate.modules.credentials.infrastructure.secret_store import EncryptedLocalSecretStore, SecretReference


class SecretTests(unittest.TestCase):
    def test_ciphertext_is_bound_to_scope_and_revision(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "vault.db"
            vault = EncryptedLocalSecretStore(path, os.urandom(32))
            first = SecretReference(uuid4(), uuid4(), 1, "git_pat")
            second = SecretReference(first.project, first.credential, 2, "git_pat")
            sample = os.urandom(48)
            vault.put(first, sample)
            self.assertEqual(vault.get(first), sample)
            with self.assertRaises(sqlite3.IntegrityError):
                vault.put(first, os.urandom(24))
            self.assertNotIn(sample, path.read_bytes())
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE secrets SET ref=? WHERE ref=?", (second.identifier(), first.identifier()))
            with self.assertRaises(InvalidTag):
                vault.get(second)
            vault.discard(second)
            vault.discard(second)
            with self.assertRaises(KeyError):
                vault.get(second)
