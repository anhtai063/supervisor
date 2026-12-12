import json
import sys

import pytest

from modules.legacy.storage import Storage
from modules.ops.interface.storage_admin import main
from modules.policy.domain.task_manifest import ManifestError, parse_manifest


BASE = "a" * 40
REQUIRED = "- [required] T01@1: complete the required check"
OPTIONAL = "- [optional] T02@1: complete the optional check"


def manifest(*rows, revision=1, baseline=BASE):
    return "\n".join(("# Task Manifest", f"Revision: {revision}", f"Baseline: {baseline}", *rows))


def test_manifest_identity_is_stable_under_reordering():
    spec = parse_manifest(manifest(REQUIRED, OPTIONAL))
    reordered = parse_manifest(manifest(OPTIONAL, REQUIRED))
    assert spec == reordered and spec.digest == reordered.digest
    assert [task.task_id for task in spec.tasks if task.required] == ["T01"]
    assert parse_manifest(manifest("Scope: empty")).tasks == ()


@pytest.mark.parametrize("rows", [(), (REQUIRED, REQUIRED), ("- [x] T01",), ("- [required] @1: no ID",)])
def test_manifest_rejects_implicit_or_ambiguous_scope(rows):
    with pytest.raises(ManifestError):
        parse_manifest(manifest(*rows))


def test_approval_is_persisted_and_conflicting_revisions_are_rejected(tmp_path):
    store = Storage(tmp_path)
    assert store.approved_manifest(1) is None
    accepted = store.approve_manifest(1, manifest(REQUIRED, OPTIONAL))
    assert Storage(tmp_path).approved_manifest(1) == accepted
    assert store.approve_manifest(1, manifest(OPTIONAL, REQUIRED)) == accepted
    with pytest.raises(ManifestError, match="manifest revision"):
        store.approve_manifest(1, manifest(REQUIRED))
    with pytest.raises(ManifestError, match="advanced task revision"):
        store.approve_manifest(1, manifest(REQUIRED + " changed", revision=2))
    store.approve_manifest(1, manifest(OPTIONAL, revision=2))
    with pytest.raises(ManifestError, match="advanced task revision"):
        store.approve_manifest(1, manifest(REQUIRED, OPTIONAL, revision=3))
    revised = store.approve_manifest(1, manifest(REQUIRED.replace("@1", "@2"), OPTIONAL, revision=3))
    assert Storage(tmp_path).approved_manifest(1) == revised


def test_operator_can_register_approved_manifest_from_file(tmp_path, monkeypatch, capsys):
    source = tmp_path / "approved.md"
    source.write_text(manifest(REQUIRED), encoding="utf-8")
    data = tmp_path / "data"
    monkeypatch.setattr(sys, "argv", ["storage_admin", "approve-manifest", str(data), str(source)])
    main()
    response = json.loads(capsys.readouterr().out)
    approved = Storage(data).approved_manifest(1)
    assert response == {"revision": approved.revision, "digest": approved.digest}
