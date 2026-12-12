import ast
import sys
import tomllib
from importlib.util import resolve_name
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / "src"
REFACTOR = SRC.parent / "docs" / "refactor"


def imported_names(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = resolve_name("." * node.level + module, package)
            yield module, node.lineno
            for alias in node.names:
                yield f"{module}.{alias.name}", node.lineno


def test_architecture():
    config = tomllib.loads((REFACTOR / "module-map.toml").read_text(encoding="utf-8"))
    order = config["order"]
    allowed = {layer: set(order[:index]) for index, layer in enumerate(order)}
    allowed["bootstrap"].add("legacy")
    allowed["legacy"] = set(config["legacy_may_import"])
    allowed["ops"] = set(config["ops_may_import"])
    allowed["reviewer"] = set()

    assert config["modules"].keys() == allowed.keys()
    owners = {}
    for layer, modules in config["modules"].items():
        for module in modules:
            assert module not in owners, f"Duplicate module assignment: {module}"
            owners[module] = layer

    files = {
        path.relative_to(SRC).with_suffix("").as_posix(): path
        for path in SRC.rglob("*.py")
        if not any(
            name.startswith(".") or name in {"__pycache__", "node_modules"}
            for name in path.relative_to(SRC).parts
        )
    }
    assert files.keys() == owners.keys(), (
        f"Unmapped files: {sorted(files.keys() - owners.keys())}; "
        f"Missing files: {sorted(owners.keys() - files.keys())}"
    )
    import_names = {module: module.removeprefix("backend/").replace("/", ".") for module in owners}
    assert len(set(import_names.values())) == len(import_names), "Duplicate Python import names"
    import_owners = {name: owners[module] for module, name in import_names.items()}
    import_owners.update(
        (module.replace("/", "."), layer) for module, layer in owners.items() if module.startswith("backend/")
    )

    violations = set()
    for module, path in files.items():
        layer = owners[module]
        package = import_names[module].rpartition(".")[0]
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for name, line in imported_names(tree, package):
            target = name
            while target not in import_owners and "." in target:
                target = target.rpartition(".")[0]
            target_layer = import_owners.get(target)
            if target_layer is None:
                forbidden = layer == "policy" and target not in sys.stdlib_module_names
            else:
                forbidden = target_layer != layer and target_layer not in allowed[layer]
            if forbidden:
                source = path.relative_to(SRC).as_posix()
                violations.add(f"{module} -> {target} ({source}:{line})")

    baseline = set((REFACTOR / "architecture-baseline.txt").read_text(encoding="utf-8").splitlines())
    assert violations == baseline, (
        f"New violations: {sorted(violations - baseline)}; "
        f"Stale baseline entries: {sorted(baseline - violations)}"
    )
