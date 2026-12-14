"""Integration test bindings for access vault."""

from modules.access.infrastructure.credential_vault import (
    GitAuth, Keyring, Secret, VaultError, git_env, host_of_remote, list_credentials,
    new_key_entry, normalize_host, redact, reencrypt_all, resolve, revoke, rotate, store,
    _secret as validate_secret,
)

__all__ = [
    "GitAuth", "Keyring", "Secret", "VaultError", "git_env", "host_of_remote", "list_credentials",
    "new_key_entry", "normalize_host", "redact", "reencrypt_all", "resolve", "revoke", "rotate",
    "store", "validate_secret",
]
