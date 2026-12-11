"""Operator-provisioned managed workflows, served by the existing MCP listener.

This transitional bootstrap is not the future web onboarding interface.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import UUID

from command_args import split_command
from isolated_executor import ExecutionPolicy, FetchIdentity
from managed_report_storage import ManagedReportStorage
from managed_workflow import ManagedWorkflowOperations, WorkflowExecution
from project_registry import ProjectRegistry
from project_routing import ProjectRouter
from task_manifest import parse_manifest
from verifier import Verifier


def build_managed_router(dsn: str, profiles_path: str | None, *, portal_root=None,
                         tool_cache=None, reviewer_models=("strong",), vault_keys=None) -> ProjectRouter:
    registry = ProjectRegistry(dsn)
    registry.migrate()
    profiles = json.loads(Path(profiles_path).read_text(encoding="utf-8")) if profiles_path else []
    if not isinstance(profiles, list) or (not profiles and not portal_root):
        raise ValueError("managed profiles must be a non-empty list")
    executions = {}
    workspaces = set()
    for item in profiles:
        scope = UUID(item["project_id"]), UUID(item["workflow_id"])
        project = registry.get_workflow(*scope)
        if project is None or scope in executions:
            raise ValueError("unknown or duplicate managed workflow")
        repo = Path(item["repo_path"]).resolve(strict=True)
        if not repo.is_dir() or repo in workspaces:
            raise ValueError("managed workflows require distinct repository directories")
        workspaces.add(repo)
        build, test = item.get("build_cmd", ""), item["test_cmd"]
        if not test.strip() or not split_command(test):
            raise ValueError("managed test command is required")
        if build:
            split_command(build)
        timeout = item.get("test_timeout_sec", 300)
        budget = item.get("budget_limit", 0)
        review_timeout = item.get("review_timeout", 30)
        max_rounds, max_same_error = item.get("max_rounds", 10), item.get("max_same_error", 3)
        if (type(max_rounds) is not int or not 1 <= max_rounds <= 1000
                or type(max_same_error) is not int or not 1 <= max_same_error <= 100):
            raise ValueError("invalid managed round limits")
        if (type(timeout) is not int or timeout < 1 or (budget is not None and (type(budget) is not int or budget < 0))
                or type(review_timeout) is not int or not 1 <= review_timeout <= 300):
            raise ValueError("invalid managed execution limits")
        manifest_path = item.get("manifest_path")
        manifest = parse_manifest(Path(manifest_path).read_text(encoding="utf-8")) if manifest_path else None
        # Managed workflows always run untrusted commands under an explicit policy.
        isolation = item.get("isolation", {})
        if not isinstance(isolation, dict) or set(isolation) - {
                "env_allow", "max_file_mb", "open_files", "memory_mb", "cpu_slack_sec", "require_namespaces",
                "scope_filesystem", "readonly_paths", "export_tree", "network", "max_processes",
                "cgroup_parent", "cgroup_memory_mb", "cgroup_max_pids"}:
            raise ValueError("invalid managed isolation settings")
        values = {**isolation, "env_allow": tuple(isolation.get("env_allow", ())),
                  "readonly_paths": tuple(isolation.get("readonly_paths", ()))}
        fetch = item.get("git_fetch")
        if fetch is not None and (not isinstance(fetch, dict) or not fetch or set(fetch) - {
                "home", "ssh_key", "known_hosts", "git_config"} or "home" not in fetch):
            raise ValueError("invalid managed git fetch identity")
        verifier = Verifier(str(repo), build, test, timeout, expected_remote=project.git_remote,
                            expected_branch=project.git_branch, policy=ExecutionPolicy(**values),
                            fetch_identity=None if fetch is None else FetchIdentity(**fetch))
        executions[scope] = WorkflowExecution(verifier, manifest, budget, review_timeout, max_rounds, max_same_error)
    store = ManagedReportStorage(dsn)
    portal = None
    if portal_root:
        from portal_activation import PortalActivation

        loopback_projects = json.loads(os.environ.get("SUPERVISOR_PORTAL_PRIVATE_LOOPBACK_PROJECTS", "[]"))
        if not isinstance(loopback_projects, list) or any(not isinstance(project, str) for project in loopback_projects):
            raise ValueError("portal private loopback requires a list of project UUIDs")
        portal = PortalActivation(
            dsn, portal_root, tool_cache, reviewer_models, executions.keys(), vault_keys,
            verifier_loopback_projects={UUID(project) for project in loopback_projects},
        )
        automatic_profiles = os.getenv("SUPERVISOR_PORTAL_ACTIVATION_PROFILES")
        if automatic_profiles:
            from automatic_activation import AutomaticActivation

            portal.automatic = AutomaticActivation.from_file(portal, vault_keys, automatic_profiles)
    operations = ManagedWorkflowOperations(store, executions, resolve_execution=portal.execution if portal else None)
    preflight = None
    prefixes = json.loads(os.environ.get("SUPERVISOR_PREFLIGHT_BRANCH_PREFIXES", "{}"))
    if not isinstance(prefixes, dict):
        raise ValueError("preflight branch prefixes must be mapped by workflow UUID")
    if prefixes:
        from preflight import Preflight, valid_branch
        from preflight_queue import PreflightQueue

        allowed = {}
        for workflow_id, prefix in prefixes.items():
            if not isinstance(prefix, str) or not prefix.endswith("/") or not valid_branch(prefix + "task"):
                raise ValueError("invalid preflight branch prefix")
            allowed[UUID(workflow_id)] = prefix

        def resolve(context):
            return executions.get((context.project.id, context.workflow_id)) or (
                portal.execution(context) if portal else None
            )

        queue = PreflightQueue(dsn, parallel=int(os.environ.get("SUPERVISOR_PREFLIGHT_PARALLEL", "2")),
                               per_project=int(os.environ.get("SUPERVISOR_PREFLIGHT_PER_PROJECT", "1")))
        preflight = Preflight(queue, registry, resolve, allowed, operations.owns_runtime)
    github_reviews = {}
    review_config = os.getenv("SUPERVISOR_GITHUB_REVIEW_CONFIG")
    if review_config:
        from github_review import load_github_reviews

        github_reviews = load_github_reviews(review_config)
        if preflight is None or not github_reviews.keys() <= preflight.allowed_prefixes.keys():
            raise ValueError("GitHub review requires preflight on each configured workflow")
    return ProjectRouter(registry, operations, portal, preflight=preflight, github_reviews=github_reviews)
