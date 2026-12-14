"""Regression tests for the opt-in dependency report."""

import ast
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.testdeps import report
from tools.testdeps.imports import imports, violation
from tools.testdeps.signals import signals


def test_imports_include_local_conditional_relative_and_literal_loads():
    path = Path("src/backend/modules/project/tests/application/test_example.py")
    tree = ast.parse("""
def example(flag):
    if flag:
        from .test_peer import _factory
        from importlib import import_module as load
        load('backend.modules.bootstrap.interface.server')
""")
    rules = {row[3] for line, name in imports(tree, path)
             if (row := report.check_import(path, line, name))}
    assert rules == {"private-test-import", "bootstrap-import"}


def test_owner_layers_and_public_dependencies():
    config = dict(report.CONFIG, depends_on={"project": ["access"]})

    def rule(layer, target):
        return violation("project", layer, target, config)

    assert rule("domain", "modules.project.domain.model") is None
    assert rule("domain", "modules.project.application.service") == "own-layer"
    assert rule("domain", "modules.access.api") == "cross-dependency"
    assert rule("application", "modules.access.testing.factory") is None
    assert rule("application", "modules.policy.api") == "cross-dependency"
    assert rule("application", "backend.modules.access.infrastructure.db") == "cross-internal"
    assert rule("application", "testkit.git") == "testkit-layer"
    assert rule("infrastructure", "testkit.git") is None
    assert rule("contract", "modules.access.testing") == "contract-api"
    assert rule("contract", "modules.access.api") is None
    assert rule("production", "modules.project.testing") == "production-test-import"
    assert violation("testkit", "unclassified", "modules.access.api", config) == "testkit-business"
    for group in ("system", "e2e"):
        assert violation(group, "unclassified", "modules.access.api", config) is None
        assert violation(group, "unclassified", "modules.access.testing", config) is None
        assert violation(group, "unclassified", "modules.access.domain", config) == "cross-internal"


def test_bootstrap_exception_is_for_wiring_only():
    wiring = Path("tests/bootstrap/test_host.py")
    domain = Path("src/backend/modules/bootstrap/tests/domain/test_host.py")
    target = "modules.bootstrap.interface.server"
    assert report.check_import(wiring, 1, target) is None
    assert report.check_import(domain, 1, target)[3] == "bootstrap-import"
    for path in (wiring, domain):
        assert report.check_import(path, 1, "modules.access.infrastructure.db")[3] == "cross-internal"
        tree = ast.parse("import modules.access as a\na.Store()\nsql = 'SELECT * FROM projects'")
        assert {rule for _, rule, _ in signals(tree, *report.scope(path), report.CONFIG)} == {
            "foreign-table-candidate", "foreign-constructor-candidate",
        }


def test_markers_and_foreign_candidates():
    tree = ast.parse("""
import pytest as pt
from modules.access.infrastructure import Accounts as Store
@pt.mark.postgres
def sample():
    Store()
    query = 'select * from management_accounts join projects on true'
""")
    rows = list(signals(tree, "project", "application", report.CONFIG))
    assert {rule for _, rule, _ in rows} == {
        "resource-marker", "foreign-table-candidate", "foreign-constructor-candidate",
    }
    assert len(rows) == 3


def test_report_does_not_fail_on_findings(tmp_path, monkeypatch):
    path = Path("tests/system/test_example.py")
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text("import modules.project.infrastructure.db", encoding="utf-8")
    output = tmp_path / "report.csv"
    monkeypatch.setattr(report, "ROOT", tmp_path)
    monkeypatch.setattr(report, "sources", lambda: [path])
    monkeypatch.setattr("sys.argv", ["report", "--output", str(output)])
    assert report.main() is None
    assert "system,tests/system/test_example.py,1,cross-internal," in output.read_text()


def test_shared_testkit_is_scanned_as_technical_code(tmp_path, monkeypatch):
    path = Path("testkit/git.py")
    (tmp_path / path).parent.mkdir()
    (tmp_path / path).write_text("def setup():\n    import modules.project.api.scope\n")
    monkeypatch.setattr(report, "ROOT", tmp_path)
    assert path in set(report.sources())
    assert list(report.scan(path)) == [
        ("testkit", "testkit/git.py", 2, "testkit-business", "modules.project.api.scope")
    ]


def test_runtime_recognizes_test_helper_roots():
    from tools.testdeps import runtime

    for path in ("testkit/gitrepo.py", "src/backend/modules/workflow/testing/runtime.py", "conftest.py"):
        assert runtime._source(str(report.ROOT / path)) == Path(path)
    assert runtime._source(str(report.ROOT / "src/backend/modules/project/api/scope.py")) is None


def test_dynamic_import_reports_and_restores_hooks():
    from tools.testdeps import runtime

    cleanup = []
    lines = []
    config = SimpleNamespace(stash=pytest.Stash(), add_cleanup=cleanup.append)
    terminal = SimpleNamespace(section=lines.append, write_line=lines.append)
    original = importlib.import_module
    runtime.pytest_configure(config)
    try:
        target = ".".join(("modules", "policy", "domain", "rules"))
        assert importlib.import_module(target) is original(target)
        runtime.pytest_terminal_summary(terminal, config)
        assert any(f"cross-internal {target}" in line for line in lines)
    finally:
        for undo in reversed(cleanup):
            undo()
    assert importlib.import_module is original
