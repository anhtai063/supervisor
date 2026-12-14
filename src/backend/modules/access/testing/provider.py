"""Integration test bindings for access provider."""

from modules.access.infrastructure import reviewer_provider as _provider
from modules.access.infrastructure.reviewer_provider import (
    Provider,
    ProviderError,
    connection_test,
    load_key,
    load_row,
    validate_url,
)

__all__ = [
    "Provider", "ProviderError", "connection_test", "load_key", "load_row",
    "patch_connection_test", "validate_url",
]


def patch_connection_test(monkeypatch, probe):
    monkeypatch.setattr(_provider, "connection_test", probe)
