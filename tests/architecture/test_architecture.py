import ast
import re
import sys
import tomllib
from collections import defaultdict
from importlib.util import resolve_name
from pathlib import Path


SRC = Path(__file__).resolve().parents[2] / "src"
REFACTOR = SRC.parent / "docs" / "refactor"

# Stdlib modules that give a module file, process, DB, network, thread, id or
# randomness access. `policy` must stay free of all of them.
POLICY_FORBIDDEN_STDLIB = frozenset({
    "asyncio", "ctypes", "http", "multiprocessing", "os", "pathlib", "random",
    "resource", "secrets", "shutil", "signal", "socket", "sqlite3", "ssl",
    "subprocess", "tempfile", "threading", "urllib", "uuid",
})
# Dynamic loading hides edges from this gate; only `bootstrap` may use it.
DYNAMIC_IMPORT_MODULES = frozenset({"importlib", "runpy"})

PROJECT_SQL_OPERATIONS = {
    "modules.workflow.infrastructure.managed_report_storage": {
        "ManagedReportStorage.claim_is_active": {"REPORT_JOIN", "REPORT_ALLOWED"},
        "ManagedReportStorage.pending_reviews": {"REPORT_JOIN", "REPORT_ALLOWED"},
    },
    "modules.verification.infrastructure.preflight_queue": {
        "PreflightQueue.review_status": {"EVIDENCE_JOIN", "PREFLIGHT_ALLOWED"},
        "PreflightQueue.claim": {"EXPIRY_SCOPE", "PREFLIGHT_REVOKED"},
        "PreflightQueue._update": {"AUTHORIZATION_JOIN", "PREFLIGHT_ALLOWED", "AUTHORIZATION_LOCK"},
    },
    "modules.onboarding.infrastructure.setup_jobs": {
        "process_next.lock_next": {"SETUP_FIELDS", "SETUP_JOIN"},
    },
}


def test_project_sql_fragment_ownership():
    for module, path in source_files().items():
        tree = ast.parse(path.read_bytes(), filename=str(path))
        operations = PROJECT_SQL_OPERATIONS.get(import_name(module), {})
        statements = set()
        approved_refs = set()

        def inspect(node, scope=()):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                scope = (*scope, node.name)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    names = (getattr(node, "module", "") or "", alias.name)
                    if any("sql_fragments" in name.split(".") for name in names):
                        assert (operations and node in tree.body and isinstance(node, ast.ImportFrom)
                                and not node.level and node.module == "modules.project.infrastructure"
                                and alias.name == "sql_fragments" and not alias.asname), (path, node.lineno)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "execute" and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "db" and node.args and isinstance(node.args[0], ast.JoinedStr)):
                refs = [value.value for value in node.args[0].values
                        if isinstance(value, ast.FormattedValue) and isinstance(value.value, ast.Attribute)
                        and isinstance(value.value.value, ast.Name) and value.value.value.id == "sql_fragments"]
                if refs:
                    name = ".".join(scope)
                    assert name not in statements and {ref.attr for ref in refs} == operations.get(name), (
                        path, node.lineno, name,
                    )
                    statements.add(name)
                    approved_refs.update(refs)
            if isinstance(node, ast.Attribute):
                assert node.attr != "sql_fragments", (path, node.lineno)
                if isinstance(node.value, ast.Name) and node.value.id == "sql_fragments":
                    assert node in approved_refs, (path, node.lineno, node.attr)
                    return
            if isinstance(node, ast.Name):
                assert node.id != "sql_fragments", (path, node.lineno)
            for child in ast.iter_child_nodes(node):
                inspect(child, scope)

        inspect(tree)


def read_map():
    config = tomllib.loads((REFACTOR / "module-map.toml").read_text(encoding="utf-8"))
    order = config["order"]
    allowed = {layer: set(order[:index]) for index, layer in enumerate(order)}
    allowed["ops"] = set(config["ops_may_import"])
    allowed["reviewer"] = set()
    allowed["connector"] = set()
    return config, allowed


def owners_of(config):
    owners = {}
    for layer, modules in config["modules"].items():
        for module in modules:
            assert module not in owners, f"Duplicate module assignment: {module}"
            owners[module] = layer
    return owners


def source_files():
    files = {}
    for path in sorted(SRC.rglob("*.py")):
        parts = path.relative_to(SRC).parts
        if "tests" in parts or any(part.startswith(".") or part in {"__pycache__", "node_modules"} for part in parts):
            continue
        files[path.relative_to(SRC).with_suffix("").as_posix()] = path
    return files


def import_name(module):
    return module.removeprefix("backend/").replace("/", ".")


def imported_names(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                assert package, "relative import in a top-level module"
                module = resolve_name("." * node.level + (node.module or ""), package)
            else:
                module = node.module or ""
            yield module, node.lineno
            for alias in node.names:
                yield f"{module}.{alias.name}", node.lineno


def find_cycles(edges, nodes):
    index, low, stack, on_stack, found, counter = {}, {}, [], set(), [], [0]

    def visit(node):
        index[node] = low[node] = counter[0]
        counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for target in edges.get(node, ()):
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in on_stack:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            component = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                found.append(sorted(component))

    for node in sorted(nodes):
        if node not in index:
            visit(node)
    return found


def analyze():
    config, allowed = read_map()
    owners = owners_of(config)
    import_owners = {import_name(module): layer for module, layer in owners.items()}
    assert len(import_owners) == len(owners), "Duplicate source import name"
    import_aliases = {module.replace("/", "."): import_name(module) for module in owners}
    findings = defaultdict(list)
    edges = defaultdict(set)

    for module, path in source_files().items():
        if module not in owners:
            continue
        layer = owners[module]
        dotted = import_name(module)
        package = dotted.rpartition(".")[0]
        relative = path.relative_to(SRC).as_posix()
        tree = ast.parse(path.read_bytes(), filename=str(path))

        for name, line in imported_names(tree, package):
            target = name
            while target not in import_owners and target not in import_aliases and "." in target:
                target = target.rpartition(".")[0]
            target = import_aliases.get(target, target)
            where = f"{relative}:{line}"
            target_layer = import_owners.get(target)
            if target_layer is None:
                root = target.split(".")[0]
                if layer == "policy" and (
                    root not in sys.stdlib_module_names or root in POLICY_FORBIDDEN_STDLIB
                ):
                    findings[f"purity: {dotted} -> {target}"].append(where)
                if root in DYNAMIC_IMPORT_MODULES and layer != "bootstrap":
                    findings[f"dynamic: {dotted} -> {root}"].append(where)
                continue
            if target == dotted:
                continue
            edges[dotted].add(target)
            if target_layer != layer and target_layer not in allowed[layer]:
                findings[f"layer: {dotted} -> {target}"].append(where)

        if layer != "bootstrap":
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "__import__"
                ):
                    findings[f"dynamic: {dotted} -> __import__"].append(f"{relative}:{node.lineno}")

    for component in find_cycles(edges, set(import_owners)):
        findings["cycle: " + ",".join(component)].append("import graph, all scopes")
    return findings


def read_baseline():
    path = REFACTOR / "architecture-baseline.txt"
    if not path.exists():
        return set()
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def test_module_map_covers_every_source_file():
    config, allowed = read_map()
    assert config["modules"].keys() == allowed.keys()
    owners = owners_of(config)
    files = source_files()
    assert files.keys() == owners.keys(), (
        f"Unmapped files: {sorted(files.keys() - owners.keys())}; "
        f"Missing files: {sorted(owners.keys() - files.keys())}"
    )


def test_architecture_rules():
    findings = analyze()
    baseline = read_baseline()
    assert not [entry for entry in baseline if re.search(r":\d+\)?$", entry)], (
        "Baseline entries must not contain line numbers"
    )
    new = {key: where for key, where in findings.items() if key not in baseline}
    stale = sorted(baseline - findings.keys())
    assert not new and not stale, f"New violations: {new}; Stale baseline entries: {stale}"
