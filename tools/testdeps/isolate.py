"""Run one module's entire test directory in a fresh Python process."""

import argparse
import os
import sys

from .report import CONFIG, ROOT


def targets(module):
    if module == "bootstrap":
        return [ROOT / "tests/bootstrap"]
    if module == "connector":
        return [ROOT / "src/cli/tests", ROOT / "src/mcp_tool/tests/test_desktop_connector.py"]
    if module == "reviewer":
        return [ROOT / "src/mcp_tool/tests/test_reviewer_worker.py"]
    return [ROOT / "src/backend/modules" / module / "tests"]


def closure(module, dependencies):
    allowed = set()
    pending = [module]
    while pending:
        current = pending.pop()
        if current not in allowed:
            allowed.add(current)
            pending.extend(dependencies[current])
    return allowed


def _owner(fullname):
    # The modules namespace itself is shared, even though its empty __init__
    # is listed under bootstrap. Stop before loading the foreign package.
    name = fullname.removeprefix("src.").removeprefix("backend.")
    if name.startswith("modules."):
        return name.split(".")[1]
    if name.startswith(("mcp_tool.reviewer.", "reviewer.")):
        return "reviewer"
    if name.startswith(("mcp_tool.connector.", "supervisor_connector.")):
        return "connector"
    if name in {"mcp_tool.reviewer", "reviewer", "reviewer_worker", "activation_client"}:
        return "reviewer"
    if name in {"mcp_tool.connector", "supervisor_connector", "supervisor_cli", "supervisor_review"}:
        return "connector"
    path = name.replace(".", "/")
    for owner, entries in CONFIG["modules"].items():
        if path in entries or f"backend/{path}" in entries:
            return owner
    return None


class ImportBoundary:
    """Inspect imports from tests, helpers and production in this interpreter."""

    def __init__(self, module):
        self.allowed = closure(module, CONFIG["depends_on"])
        self.violations = set()

    def find_spec(self, fullname, path=None, target=None):
        owner = _owner(fullname)
        if owner is not None and owner not in self.allowed:
            self.violations.add(fullname)
            raise ImportError(f"Dependency outside isolated suite: {fullname} ({owner})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", choices=sorted(CONFIG["modules"]))
    module = parser.parse_args().module
    paths = targets(module)
    missing = [p for p in paths if not p.is_file() and not any(p.rglob("test_*.py"))]
    if missing:
        print("NO_TESTS", module, *missing)
        return 5

    # A CI environment must not inject other test paths via PYTEST_ADDOPTS.
    os.environ.pop("PYTEST_ADDOPTS", None)
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    boundary = ImportBoundary(module)
    print("ISOLATE", module, "allowed:", *sorted(boundary.allowed), flush=True)
    sys.meta_path.insert(0, boundary)
    try:
        import pytest

        result = pytest.main([
            "-q", "-rs", "--tb=short", "-p", "pytest_asyncio.plugin",
            "-p", "no:cacheprovider", *map(str, paths),
        ])
    finally:
        sys.meta_path.remove(boundary)
    # Tests can catch ImportError or treat an import as optional.
    if boundary.violations:
        print("BLOCKED_IMPORT", module, *sorted(boundary.violations), file=sys.stderr)
        return 1
    if result == pytest.ExitCode.NO_TESTS_COLLECTED:
        print("NO_TESTS", module)
    return int(result)


if __name__ == "__main__":
    sys.exit(main())
