"""Print a JSON module matrix for repository-relative paths, including deleted files."""

import argparse
import json
import tomllib
from pathlib import Path, PurePosixPath


MAP = Path(__file__).resolve().parents[2] / "docs/refactor/module-map.toml"
MCP_TESTS = {
    "src/mcp_tool/tests/test_desktop_connector.py": "connector",
    "src/mcp_tool/tests/test_reviewer_worker.py": "reviewer",
}


def _owner(path, owners):
    """Return owner and whether the change is local to its own test suite."""
    parts = path.parts
    if ".." in parts:
        return None, False
    if path.as_posix() in owners:
        return owners[path.as_posix()], False
    if parts[:3] == ("src", "backend", "modules") and len(parts) >= 5:
        if parts[4] == "tests":
            return parts[3], True
        if path.suffix == ".py":
            return parts[3], False
        # Migration directories contain shared tables, even under a single module.
        return None, False
    if parts[:2] == ("tests", "bootstrap"):
        return "bootstrap", True
    if parts[:2] == ("src", "cli"):
        return "connector", parts[2:3] == ("tests",)
    if parts[:3] == ("src", "mcp_tool", "connector"):
        return "connector", False
    if parts[:3] == ("src", "mcp_tool", "reviewer") and path.suffix == ".py":
        return "reviewer", False
    return MCP_TESTS.get(path.as_posix()), True


def affected(paths, config):
    """Expand changed production owners through direct reverse dependencies."""
    modules = config["modules"]
    dependencies = config["depends_on"]
    if modules.keys() != dependencies.keys():
        raise ValueError("Every module must have a depends_on entry")
    consumers = {name: set() for name in modules}
    for consumer, providers in dependencies.items():
        for provider in providers:
            consumers[provider].add(consumer)
    owners = {f"src/{file}.py": name for name, files in modules.items() for file in files}
    changed, tests_only = set(), set()
    for raw in paths:
        path = PurePosixPath(str(raw).replace("\\", "/"))
        owner, local = _owner(path, owners)
        if owner not in modules:
            return sorted(modules)
        (tests_only if local else changed).add(owner)

    pending = list(changed)
    while pending:
        for consumer in consumers[pending.pop()] - changed:
            changed.add(consumer)
            pending.append(consumer)
    return sorted((changed | tests_only) or modules)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="No paths or unknown inputs select all modules.")
    args = parser.parse_args()
    config = tomllib.loads(MAP.read_text(encoding="utf-8"))
    print(json.dumps(affected(args.paths, config)))


if __name__ == "__main__":
    main()
