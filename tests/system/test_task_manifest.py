import pytest

from tests.gitrepo import Sandbox, git
from tests.support.mcp import managed_server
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


def test_revision_and_scope_changes_invalidate_manifest_identity():
    approved = parse_manifest(manifest(REQUIRED, OPTIONAL))
    for spec in (
        manifest(REQUIRED), manifest(REQUIRED, OPTIONAL, revision=2),
        manifest(REQUIRED + " changed", OPTIONAL), manifest(REQUIRED.replace("@1", "@2"), OPTIONAL),
    ):
        assert parse_manifest(spec).digest != approved.digest


def test_operator_supplies_approved_manifest_from_file(tmp_path, schema_dsn):
    repo = Sandbox(tmp_path)
    source = tmp_path / "approved.md"
    source.write_text(manifest(REQUIRED, baseline=git(repo.dev, "rev-parse", "HEAD")), encoding="utf-8")
    with managed_server(schema_dsn, repo, manifest_path=str(source)) as target:
        assert target.registry.get_workflow(target.project, target.workflow) is not None
    source.write_text(manifest(REQUIRED, REQUIRED), encoding="utf-8")
    with pytest.raises(ManifestError):
        with managed_server(schema_dsn, repo, manifest_path=str(source)):
            pytest.fail("ambiguous scope accepted")
