"""Report static import edges without importing the modules being inspected."""

import ast
from importlib.util import resolve_name


def _resolve(name, package):
    try:
        return resolve_name(name, package)
    except ImportError:
        # A failed optional relative import must not stop the remaining scan.
        return name.lstrip(".")


def imports(tree, path):
    """Yield one dotted target per imported name, including literal dynamic imports.

    Relative names follow the containing package, not the invocation directory.
    Aliases for importlib are syntactic hints, not a data-flow or shadowing model.
    """
    package = ".".join(path.parent.parts)
    libraries = {"importlib"}
    loaders = {"__import__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "importlib":
                    libraries.add(alias.asname or alias.name)
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            if node.level:
                base = _resolve(base, package)
            for alias in node.names:
                if (base, alias.name) in {("importlib", "import_module"), ("builtins", "__import__")}:
                    loaders.add(alias.asname or alias.name)
                yield node.lineno, f"{base}.{alias.name}"

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            if func.id not in loaders:
                continue
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            if not ((func.attr == "import_module" and func.value.id in libraries)
                    or (func.attr == "__import__" and func.value.id == "builtins")):
                continue
        else:
            continue
        keywords = {kw.arg: kw.value for kw in node.keywords}
        name = node.args[0] if node.args else keywords.get("name")
        if not isinstance(name, ast.Constant) or not isinstance(name.value, str):
            continue
        anchor = node.args[1] if len(node.args) > 1 else keywords.get("package")
        base = anchor.value if isinstance(anchor, ast.Constant) and isinstance(anchor.value, str) else package
        yield node.lineno, _resolve(name.value, base)


def _dependencies(owner, config):
    explicit = config.get("depends_on", {})
    if owner in explicit:
        return explicit[owner]
    if owner == "ops":
        return config.get("ops_may_import", ())
    order = config.get("order", ())
    return order[:order.index(owner)] if owner in order else ()


def _module(parts, config):
    if parts[0] == "modules" and len(parts) >= 2:
        return parts[1], parts[2:]
    # Flat launchers (including server) have the owner recorded in the map.
    for owner, files in config.get("modules", {}).items():
        if f"backend/{parts[0]}" in files:
            return owner, parts[1:]
    return None, []


_OWN = {
    "domain": {"domain"},
    "application": {"domain", "application", "testing", "api"},
    "infrastructure": {"domain", "application", "infrastructure", "testing", "api"},
    "interface": {"domain", "application", "interface", "testing", "api"},
}


def violation(owner, layer, target, config):
    """Return the most specific rule for this edge, or None for an allowed edge.

    The layer 'production' only checks reverse test dependencies. Production
    layering stays in the existing gate. Flat tests have no inferred layer.
    """
    parts = target.removeprefix("src.").removeprefix("backend.").split(".")
    is_test = any(part.startswith("test_") for part in parts)
    helper = parts[0] == "tests"
    kit = parts[0] == "testkit"
    if layer == "production":
        if kit or "testing" in parts or "tests" in parts or is_test:
            return "production-test-import"
        return None
    if is_test:
        return "private-test-import" if parts[-1].startswith("_") else "test-import"
    if ("tests" in parts or "testing" in parts) and parts[-1].startswith("_"):
        return "private-test-import"
    wiring = owner == "bootstrap" and layer == "wiring"
    shared = wiring or owner in {"system", "e2e", "support", "architecture"}
    if helper and not shared:
        return "shared-helper"
    if kit and not shared and owner != "testkit" and layer != "infrastructure":
        return "testkit-layer"
    module, tail = _module(parts, config)
    if module is None:
        return None
    if owner == "testkit":
        return "testkit-business"
    if module == "bootstrap" and not wiring:
        return "bootstrap-import"
    surface = tail[0] if tail else None
    if layer == "contract" and surface != "api":
        return "contract-api"
    if module == owner:
        if layer in _OWN and surface not in _OWN[layer]:
            return "own-layer"
        return None
    if surface not in {"api", "testing"}:
        return "cross-internal"
    if any(part.startswith("_") for part in tail):
        return "private-api"
    if not shared and (layer == "domain" or module not in _dependencies(owner, config)):
        return "cross-dependency"
    return None
