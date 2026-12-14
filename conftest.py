import os

import pytest

from tests.support.postgres import schema_dsn as schema_dsn


@pytest.fixture
def migrated_schema_dsn(schema_dsn):
    from testkit.schema import migrate_postgres

    migrate_postgres(schema_dsn)
    return schema_dsn


def _clear_runtime_config(monkeypatch):
    names = {
        "REPO_PATH", "BUILD_CMD", "TEST_CMD", "TEST_TIMEOUT_SEC", "DATA_DIR",
        "MAX_ROUNDS", "MAX_SAME_ERROR", "DAILY_STRONG_BUDGET", "NOTIFY_URL",
    }
    for name in os.environ.copy():
        if name in names or name.startswith(("SUPERVISOR_", "LLM_")):
            monkeypatch.delenv(name)


@pytest.fixture(scope="session", autouse=True)
def isolate_session_config():
    # Session fixtures can build a server before function fixtures run.
    with pytest.MonkeyPatch.context() as patch:
        _clear_runtime_config(patch)
        yield


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch, tmp_path):
    _clear_runtime_config(monkeypatch)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def git_sandbox_factory():
    from testkit.gitrepo import Sandbox

    return Sandbox


@pytest.fixture
def mcp_target(tmp_path, schema_dsn, git_sandbox_factory):
    from tests.support.mcp import managed_server

    with managed_server(schema_dsn, git_sandbox_factory(tmp_path)) as target:
        yield target
