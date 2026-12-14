"""SQLite schema resources and publication fault injection."""
from pathlib import Path

from modules.ops.infrastructure import sqlite_schema as _schema
from modules.ops.infrastructure.sqlite_schema import StorageError, connect, initialize, publish_new, validate_contents

__all__ = [
    "StorageError", "connect", "initialize", "migration_path", "patch_publication",
    "publish_new", "validate_contents",
]


def migration_path(name):
    return Path(_schema.__file__).with_name("migrations") / name


def patch_publication(monkeypatch, publish):
    monkeypatch.setattr(_schema, "publish_new", publish)
