"""Rehearsal operations and validation fault injection."""
from modules.ops.infrastructure import sqlite_pg_rehearsal as _rehearsal
from modules.ops.infrastructure.sqlite_pg_rehearsal import import_copy, restore_copy, validate_contents

__all__ = ["import_copy", "restore_copy", "validate_contents", "patch_validation", "patch_backup"]


def patch_validation(monkeypatch, validate):
    monkeypatch.setattr(_rehearsal, "validate_contents", validate)


def patch_backup(monkeypatch, operation, replacement):
    """Inject a failure where the restore actually looks up each operation."""
    if operation == "publish_new":
        from modules.ops.testing.schema import patch_publication

        patch_publication(monkeypatch, replacement)
    elif operation in {"connect", "initialize", "validate_contents"}:
        monkeypatch.setattr(_rehearsal, operation, replacement)
    else:
        raise ValueError(operation)
