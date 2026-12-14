"""Keep the isolation matrix aligned with direct production imports."""

import ast
from pathlib import Path

from tools.testdeps.imports import imports
from tools.testdeps.report import CONFIG, OWNERS, ROOT


def test_direct_dependencies_match_production_imports():
    declared = CONFIG["depends_on"]
    assert declared.keys() == CONFIG["modules"].keys()
    aliases = {}
    for file, owner in OWNERS.items():
        dotted = ".".join(Path(file).with_suffix("").parts[1:])
        # Backend, CLI and installed connector imports can omit their source root.
        for prefix in ("", "backend.", "cli.", "mcp_tool.connector."):
            name = dotted.removeprefix(prefix)
            assert aliases.setdefault(name, owner) == owner, name

    observed = {owner: set() for owner in declared}
    for file, owner in OWNERS.items():
        tree = ast.parse((ROOT / file).read_bytes(), filename=file)
        for _, target in imports(tree, Path(file)):
            target = target.removeprefix("src.")
            while target and target not in aliases:
                target = target.rpartition(".")[0]
            if target and aliases[target] != owner:
                observed[owner].add(aliases[target])

    for owner, dependencies in declared.items():
        assert sorted(dependencies) == sorted(observed[owner]), owner
