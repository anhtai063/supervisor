"""Change review endpoints and route installation, including the TTL patch target."""

from modules.bootstrap.interface import change_review as _change_review
from modules.bootstrap.interface.change_review import CALLBACK, ENDPOINT, install_change_review, register_routes

__all__ = ["CALLBACK", "ENDPOINT", "install_change_review", "patch_review_ttl", "register_routes"]


def patch_review_ttl(monkeypatch, ttl):
    monkeypatch.setattr(_change_review, "TTL", ttl)
