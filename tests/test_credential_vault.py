"""MP-20-02 slice 1: encrypted, project-scoped Git credential vault (PostgreSQL for the DB tests)."""
import base64
import os
import pickle
from uuid import uuid4

import pytest

if not os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN"):
    pytest.importorskip("cryptography")

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.access.infrastructure import credential_vault as vault
from modules.access.infrastructure.credential_vault import Keyring, VaultError
from modules.project.infrastructure.management_queries import lock_project

TOKEN = "ghp_exampleTokenValue1234567890"


def ring(*ids):
    return Keyring.from_env(",".join(vault.new_key_entry(i) for i in (ids or ("k1",))))


def test_keyring_parsing_and_validation():
    assert ring("k1", "k0").current == "k1"
    for bad in ("", "k1", "k1:not-base64!", "k1:" + base64.b64encode(b"short").decode(),
                "bad id:" + base64.b64encode(os.urandom(32)).decode()):
        with pytest.raises(VaultError):
            Keyring.from_env(bad)
    entry = vault.new_key_entry("k1")
    with pytest.raises(VaultError):  # duplicate id
        Keyring.from_env(entry + "," + entry)


def test_encryption_is_authenticated_and_bound_to_its_aad():
    keys = ring()
    key_id, blob = keys.encrypt(b"aad-1", TOKEN)
    assert TOKEN.encode() not in blob and keys.decrypt(key_id, b"aad-1", blob) == TOKEN
    assert keys.encrypt(b"aad-1", TOKEN)[1] != blob  # fresh nonce
    for bad_aad, bad_blob, bad_key in ((b"aad-2", blob, key_id), (b"aad-1", blob[:-1] + bytes([blob[-1] ^ 1]), key_id),
                                       (b"aad-1", blob, "other"), (b"aad-1", b"short", key_id)):
        with pytest.raises(VaultError):
            keys.decrypt(bad_key, bad_aad, bad_blob)
    with pytest.raises(VaultError):  # a different master key cannot read it
        ring().decrypt(key_id, b"aad-1", blob)


@pytest.mark.parametrize("bad", ["", "short", "has space in it", "tab\there-token", "nul\0-token-value", "ünïcode-token-value", None, 12345678, "x" * 1025])
def test_secret_validation(bad):
    with pytest.raises(VaultError):
        vault._secret(bad)


@pytest.mark.parametrize("bad", ["", "a..b", "-a.com", "a.com-", "a b.com", "a/b.com", "a.com:443", None, "A" * 300])
def test_host_validation(bad):
    with pytest.raises(VaultError):
        vault.normalize_host(bad)
    assert vault.normalize_host(" GitHub.COM ") == "github.com"


@pytest.mark.parametrize("remote", ["http://github.com/o/r", "https://u:p@github.com/o/r", "https://github.com:8443/o/r", "git@github.com:o/r", "", None])
def test_remote_must_be_plain_https(remote):
    with pytest.raises(VaultError):
        vault.host_of_remote(remote)
    assert vault.host_of_remote("https://GitHub.com/o/r.git") == "github.com"


def test_secret_and_auth_never_print_or_pickle():
    auth = vault.GitAuth("github.com", "bot", vault.Secret(TOKEN), uuid4())
    for text in (repr(auth.secret), str(auth.secret), repr(auth), f"{auth}", f"{auth.secret!s}"):
        assert TOKEN not in text
    with pytest.raises(TypeError):
        pickle.dumps(auth.secret)


def test_git_env_is_host_scoped_and_redaction_removes_every_form():
    auth = vault.GitAuth("github.com", "bot", vault.Secret(TOKEN), uuid4())
    env = vault.git_env(auth)
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraHeader" and TOKEN not in env["GIT_CONFIG_VALUE_0"]
    basic = env["GIT_CONFIG_VALUE_0"].split()[-1]
    text = f"fatal: {TOKEN} / {basic} / {base64.b64encode(TOKEN.encode()).decode()} / Authorization: Basic abcdef"
    cleaned = vault.redact(text, auth)
    assert TOKEN not in cleaned and basic not in cleaned and "abcdef" not in cleaned and "[REDACTED]" in cleaned
    assert vault.redact("plain", None) == "plain"


# ---- PostgreSQL ----

@pytest.fixture()
def db():
    dsn = os.getenv("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("TEST_PROJECT_REGISTRY_POSTGRES_DSN is required")
    import psycopg
    migrate_postgres(dsn)
    with psycopg.connect(dsn) as conn:
        yield conn
        conn.rollback()


def project(db):
    ident = uuid4()
    db.execute("INSERT INTO projects(id, project_key, name, git_remote, git_branch) VALUES (%s,%s,'n','https://github.com/o/r','main')",
               (ident, "p" + ident.hex[:20]))
    return ident


def audit_actions(db, p):
    return [a for a, in db.execute("SELECT action FROM management_audit WHERE project_id=%s ORDER BY id", (p,))]


def test_store_resolve_list_without_leaking_the_secret(db):
    keys, p = ring(), project(db)
    cred = vault.store(db, keys, p, "GitHub.com", "bot", TOKEN, actor_role="admin", lock_project=lock_project)
    stored = db.execute("SELECT ciphertext FROM git_credentials WHERE id=%s", (cred,)).fetchone()[0]
    assert TOKEN.encode() not in bytes(stored)
    listing = vault.list_credentials(db, p)
    assert listing[0]["host"] == "github.com" and listing[0]["username"] == "bot" and TOKEN not in str(listing) and "ciphertext" not in str(listing)
    auth = vault.resolve(db, keys, p, "https://github.com/o/r.git", actor_role="admin")
    assert auth.secret.reveal() == TOKEN and auth.username == "bot" and TOKEN not in repr(auth)
    assert vault.resolve(db, keys, p, "https://gitlab.com/o/r") is None
    assert audit_actions(db, p) == ["git_credential_store", "git_credential_use"]


def test_one_active_credential_per_project_and_host(db):
    keys, p = ring(), project(db)
    vault.store(db, keys, p, "github.com", "bot", TOKEN, lock_project=lock_project)
    with pytest.raises(VaultError, match="rotate or revoke"):
        vault.store(db, keys, p, "github.com", "bot2", TOKEN + "2", lock_project=lock_project)
    vault.store(db, keys, p, "gitlab.com", "bot", TOKEN, lock_project=lock_project)  # another host is fine
    with pytest.raises(VaultError, match="project not found"):
        vault.store(db, keys, uuid4(), "github.com", "bot", TOKEN, lock_project=lock_project)


def test_cross_project_denial(db):
    keys, a, b = ring(), project(db), project(db)
    cred = vault.store(db, keys, a, "github.com", "bot", TOKEN, lock_project=lock_project)
    assert vault.resolve(db, keys, b, "https://github.com/o/r") is None  # same host, other project
    assert vault.list_credentials(db, b) == []
    with pytest.raises(VaultError, match="credential not found"):
        vault.rotate(db, keys, b, cred, TOKEN + "2", lock_project=lock_project)
    with pytest.raises(VaultError, match="credential not found"):
        vault.revoke(db, b, cred, lock_project=lock_project)
    assert vault.resolve(db, keys, a, "https://github.com/o/r").secret.reveal() == TOKEN  # untouched
    # Moving the row to another project (a database-level tamper) makes it undecryptable, not readable.
    db.execute("UPDATE git_credentials SET project_id=%s WHERE id=%s", (b, cred))
    with pytest.raises(VaultError, match="cannot be decrypted"):
        vault.resolve(db, keys, b, "https://github.com/o/r")


def test_rotation_replaces_the_secret_and_bumps_the_version(db):
    keys, p = ring(), project(db)
    cred = vault.store(db, keys, p, "github.com", "bot", TOKEN, lock_project=lock_project)
    vault.rotate(db, keys, p, cred, TOKEN + "-new", username="bot2", lock_project=lock_project)
    auth = vault.resolve(db, keys, p, "https://github.com/o/r")
    assert auth.secret.reveal() == TOKEN + "-new" and auth.username == "bot2"
    row = vault.list_credentials(db, p)[0]
    assert row["version"] == 2 and row["rotated_at"]
    assert audit_actions(db, p)[:2] == ["git_credential_store", "git_credential_rotate"]


def test_revocation_erases_the_ciphertext_and_allows_a_new_credential(db):
    keys, p = ring(), project(db)
    cred = vault.store(db, keys, p, "github.com", "bot", TOKEN, lock_project=lock_project)
    vault.revoke(db, p, cred, actor_role="admin", lock_project=lock_project)
    assert vault.resolve(db, keys, p, "https://github.com/o/r") is None
    assert db.execute("SELECT octet_length(ciphertext) FROM git_credentials WHERE id=%s", (cred,)).fetchone()[0] == 0
    assert vault.list_credentials(db, p)[0]["revoked"] is True
    with pytest.raises(VaultError):  # a revoked credential cannot be revoked or rotated again
        vault.revoke(db, p, cred, lock_project=lock_project)
    with pytest.raises(VaultError):
        vault.rotate(db, keys, p, cred, TOKEN + "2", lock_project=lock_project)
    vault.store(db, keys, p, "github.com", "bot", TOKEN + "-next", lock_project=lock_project)


def test_key_rotation_moves_credentials_to_the_new_key(db):
    old = ring("k1")
    p = project(db)
    vault.store(db, old, p, "github.com", "bot", TOKEN, lock_project=lock_project)
    # Build a ring that keeps k1 for decryption and uses k2 for new data.
    new = Keyring({**old._keys, "k2": os.urandom(32)}, "k2")
    assert vault.resolve(db, new, p, "https://github.com/o/r").secret.reveal() == TOKEN
    assert vault.reencrypt_all(db, new) >= 1
    assert db.execute("SELECT key_id FROM git_credentials WHERE project_id=%s", (p,)).fetchone()[0] == "k2"
    only_new = Keyring({"k2": new._keys["k2"]}, "k2")
    assert vault.resolve(db, only_new, p, "https://github.com/o/r").secret.reveal() == TOKEN


def test_unknown_key_fails_closed(db):
    p = project(db)
    vault.store(db, ring("k1"), p, "github.com", "bot", TOKEN, lock_project=lock_project)
    with pytest.raises(VaultError, match="cannot be decrypted"):
        vault.resolve(db, ring("k9"), p, "https://github.com/o/r")
