import json

import pytest

from tools.testdeps.affected import affected, main


CONFIG = {
    "modules": {
        "access": ["backend/modules/access/domain/account_rules"],
        "project": [],
        "bootstrap": ["backend/server", "mcp_tool/tools"],
        "connector": ["cli/supervisor_cli"],
        "reviewer": [],
    },
    "depends_on": {
        "access": [],
        "project": ["access"],
        "bootstrap": ["project"],
        "connector": [],
        "reviewer": [],
    },
}


def test_transitive_consumers_and_deleted_sources():
    paths = [
        r"src\backend\modules\access\domain\removed.py",
        "src/backend/modules/project/tests/test_project.py",
        "src/cli/supervisor_cli.py",
    ]
    assert affected(paths, CONFIG) == ["access", "bootstrap", "connector", "project"]


@pytest.mark.parametrize(("path", "owner"), [
    ("src/backend/modules/access/tests/domain/test_rules.py", "access"),
    ("tests/bootstrap/test_host.py", "bootstrap"),
    ("src/mcp_tool/tools.py", "bootstrap"),
    ("src/backend/server.py", "bootstrap"),
    ("src/cli/tests/test_cli_review.py", "connector"),
    ("src/mcp_tool/connector/pyproject.toml", "connector"),
    ("src/mcp_tool/tests/test_desktop_connector.py", "connector"),
    ("src/mcp_tool/tests/test_reviewer_worker.py", "reviewer"),
    ("src/mcp_tool/reviewer/removed.py", "reviewer"),
])
def test_single_owner(path, owner):
    assert affected([path], CONFIG) == [owner]


@pytest.mark.parametrize("paths", [
    [],
    ["tests/support/auth.py"],
    ["src/backend/modules/project/infrastructure/postgres_migrations/001.sql"],
    ["src/backend/modules/unknown/removed.py"],
    ["src/cli/supervisor_cli.py", "conftest.py"],
    ["src/mcp_tool/reviewer/reviewer_schema.json"],
])
def test_shared_and_unknown_inputs_keep_all_module_jobs(paths):
    assert affected(paths, CONFIG) == sorted(CONFIG["modules"])


def test_cli_prints_only_module_names(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["affected", "--", "src/backend/server.py"])
    main()
    assert json.loads(capsys.readouterr().out) == ["bootstrap"]
