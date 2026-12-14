"""Report resource use and cross-module candidates without executing tests."""

import ast
import re


# Step 0A ARCHITECTURE.md:45–54, based on writers, not migration locations.
# Prefer explicit table ownership when the module map supplies it.
_TABLES = {
    "project": (
        "projects", "project_workflows", "project_agent_tokens", "project_tokens",
        "project_budget_days", "project_release_branches", "sqlite_cutovers",
        "project_connector_codes", "connector_device_requests",
    ),
    "access": (
        "management_sessions", "management_audit", "management_login_failures",
        "management_accounts", "git_credentials", "reviewer_provider",
    ),
    "onboarding": (
        "project_setup_steps", "setup_jobs", "project_environment_profiles",
        "portal_workflow_activation", "portal_automatic_activation",
    ),
    "workflow": ("managed_report_requests",),
    "verification": ("preflight_runs",),
    "bootstrap": ("supervisor_schema_migrations",),
}
_SQL_TABLE = re.compile(
    r'\b(?:FROM|JOIN|UPDATE|INSERT\s+INTO|TRUNCATE(?:\s+TABLE)?|ALTER\s+TABLE|'
    r'DROP\s+TABLE(?:\s+IF\s+EXISTS)?)\s+(?:ONLY\s+)?'
    r'(?:"?\w+"?\s*\.\s*)?"?(\w+)"?', re.IGNORECASE,
)
_RESOURCES = {
    "postgres", "git_https", "needs_userns", "needs_job_object",
    "process", "slow", "e2e", "external",
}


def _bindings(tree):
    """Resolve ordinary import aliases, conservatively ignoring ambiguous names."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            prefix = ""
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            prefix = node.module + "."
        else:
            continue
        for alias in node.names:
            target = prefix + alias.name
            if not alias.asname and not prefix:
                target = target.split(".")[0]
            names.setdefault(alias.asname or target.split(".")[-1], set()).add(target)
    return {key: next(iter(values)) for key, values in names.items() if len(values) == 1}


def _resolve(node, bindings):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([bindings.get(node.id, node.id), *reversed(parts)])


def signals(tree, owner, layer, config):
    bindings = _bindings(tree)
    tables = {table: module for module, names in _TABLES.items() for table in names}
    tables.update(config.get("table_owners", {}))
    scoped = owner in config["modules"]
    for node in ast.walk(tree):
        if layer in {"domain", "application"} and isinstance(node, (ast.Attribute, ast.Name)):
            prefix, _, marker = _resolve(node, bindings).rpartition(".")
            if prefix == "pytest.mark" and marker in _RESOURCES:
                yield node.lineno, "resource-marker", marker
        if not scoped:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for table in sorted(set(_SQL_TABLE.findall(node.value.casefold()))):
                target = tables.get(table)
                if target and target != owner:
                    yield node.lineno, "foreign-table-candidate", f"{target}.{table}"
        if isinstance(node, ast.Call):
            target = _resolve(node.func, bindings).removeprefix("backend.")
            parts = target.split(".")
            if (len(parts) >= 3 and parts[0] == "modules" and parts[1] != owner
                    and parts[1] in config["modules"] and parts[-1][:1].isupper()
                    and parts[2] not in {"testing", "tests"}):
                yield node.lineno, "foreign-constructor-candidate", target
