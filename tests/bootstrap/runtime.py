"""Managed router and test bindings for registry and schema initialization."""

from modules.bootstrap.infrastructure import managed_runtime as _runtime
from modules.bootstrap.infrastructure.managed_runtime import build_managed_router, format_activation_status

__all__ = ["build_managed_router", "format_activation_status", "patch_registry_setup"]


def patch_registry_setup(monkeypatch, registry, migrate):
    monkeypatch.setattr(_runtime, "ProjectRegistry", registry)
    monkeypatch.setattr(_runtime, "migrate_postgres", migrate)
