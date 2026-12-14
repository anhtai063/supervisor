"""Integration test bindings for access accounts."""

from modules.access.infrastructure import accounts as _accounts

__all__ = ["patch_scrypt_cost"]


def patch_scrypt_cost(monkeypatch, cost):
    monkeypatch.setattr(_accounts, "SCRYPT_N", cost)
