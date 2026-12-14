import pytest

from tools.testdeps import isolate


def test_transitive_dependencies_stay_out_of_unrelated_suites():
    graph = {"a": ["b"], "b": ["c"], "c": [], "d": []}
    assert isolate.closure("a", graph) == {"a", "b", "c"}


@pytest.mark.parametrize("name", [
    "modules.bootstrap", "backend.modules.bootstrap.interface.server",
    "src.backend.modules.bootstrap", "server", "backend.setup_worker",
    "mcp_tool.reviewer.reviewer_worker", "supervisor_connector",
])
def test_blocked_aliases_are_recorded_even_when_error_is_caught(name):
    boundary = isolate.ImportBoundary("access")
    with pytest.raises(ImportError):
        boundary.find_spec(name)
    assert boundary.violations == {name}
    for allowed in ("modules", "modules.access.domain", "tests.support", "testkit", "pytest"):
        assert boundary.find_spec(allowed) is None


def test_missing_suite_never_falls_back_to_global_collection(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(isolate, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["isolate", "platform"])
    assert isolate.main() == 5
    assert "NO_TESTS platform" in capsys.readouterr().out
