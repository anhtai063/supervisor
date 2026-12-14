"""Exercise the dependency report's process exit status and CSV output."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


HEADER = "owner,file,line,rule,target\n"
FINDING = "support,conftest.py,1,test-import,test_peer\n"


@pytest.fixture
def run_report(tmp_path):
    root = Path(__file__).resolve().parents[2]
    package = tmp_path / "tools/testdeps"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    for name in ("report.py", "imports.py", "signals.py"):
        shutil.copyfile(root / "tools/testdeps" / name, package / name)
    config = Path("docs/refactor/module-map.toml")
    (tmp_path / config.parent).mkdir(parents=True)
    shutil.copyfile(root / config, tmp_path / config)

    def run(source, *args):
        (tmp_path / "conftest.py").write_text(source, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "tools.testdeps.report", *args],
            cwd=tmp_path, capture_output=True, text=True, check=False,
        )

    return run


def test_check_passes_clean_tree(run_report):
    result = run_report("import math\n", "--check")
    assert result.returncode == 0, result.stderr
    assert result.stdout == HEADER


@pytest.mark.parametrize(("args", "status"), [((), 0), (("--check",), 1)])
def test_only_check_blocks_on_findings(run_report, args, status):
    result = run_report("import test_peer\n", *args)
    assert result.returncode == status, result.stderr
    assert result.stdout == HEADER + FINDING


def test_failed_check_writes_requested_csv(run_report, tmp_path):
    output = tmp_path / "report.csv"
    result = run_report("import test_peer\n", "--check", "--output", str(output))
    assert result.returncode == 1, result.stderr
    assert result.stdout == ""
    assert output.read_text(encoding="utf-8") == HEADER + FINDING
