"""Management app factory and handler injection."""

from modules.bootstrap.interface import management as _management
from modules.bootstrap.interface.management import COOKIE, build_management

__all__ = ["COOKIE", "build_management", "patch_management_handler"]


def patch_management_handler(monkeypatch, factory):
    monkeypatch.setattr(_management, "build_management_handler", factory)
