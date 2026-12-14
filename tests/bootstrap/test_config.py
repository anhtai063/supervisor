import pytest

from modules.bootstrap.interface.server import Config, main
from testkit.gitrepo import Sandbox
from tests.support.mcp import managed_server


def test_global_token_cannot_replace_managed_configuration(monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "unused")
    with pytest.raises(RuntimeError, match="PostgreSQL DSN"):
        main()


def test_defaults_and_environment(monkeypatch):
    assert Config.from_env() == Config("0.0.0.0", 8765)
    monkeypatch.setenv("SUPERVISOR_HOST", "127.0.0.1")
    monkeypatch.setenv("SUPERVISOR_PORT", "9999")
    assert Config.from_env() == Config("127.0.0.1", 9999)


def test_foreign_dotenv_is_ignored(tmp_path):
    foreign = tmp_path / "checkout"
    foreign.mkdir()
    (foreign / ".env").write_text("SUPERVISOR_PORT=9999\n")
    assert Config.from_env().port == 8765


@pytest.mark.parametrize("port", ["0", "65536", "not-numeric"])
def test_bad_port_rejected(monkeypatch, port):
    monkeypatch.setenv("SUPERVISOR_PORT", port)
    with pytest.raises(ValueError):
        Config.from_env()


@pytest.mark.parametrize("profile", [
    {"max_rounds": "abc"}, {"max_rounds": 0}, {"max_same_error": -1}, {"test_timeout_sec": "x"},
    {"test_cmd": ""}, {"budget_limit": -1}, {"review_timeout": 301},
])
def test_invalid_managed_execution_configuration(schema_dsn, tmp_path, profile):
    with pytest.raises(ValueError, match="managed"):
        with managed_server(schema_dsn, Sandbox(tmp_path), **profile):
            pytest.fail("invalid profile accepted")
