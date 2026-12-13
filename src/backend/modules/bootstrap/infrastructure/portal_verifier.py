"""Build the verifier used by portal activation and onboarding jobs."""

from modules.onboarding.domain.activation import digest
from modules.onboarding.infrastructure.portal_activation import portal_tool_paths, scoped_repo
from modules.verification.application.verifier import Verifier
from modules.verification.infrastructure.isolated_executor import ExecutionPolicy
from modules.bootstrap.infrastructure.process_execution import build_process_execution


def portal_verifier(root, cache, project, remote, branch, agent, fetch, cancelled=None):
    paths = portal_tool_paths(cache, agent)
    return Verifier(
        str(scoped_repo(root, project)), agent["build_cmd"], agent["test_cmd"], agent["timeout"],
        expected_remote=remote, expected_branch=branch,
        policy=ExecutionPolicy(scope_filesystem=True, require_namespaces=True, export_tree=True,
                               network="loopback" if agent.get("private_loopback") else "none",
                               readonly_paths=tuple(paths)),
        portal_fetch_env=fetch, tool_paths=tuple(paths), profile_key=digest(agent), cancelled=cancelled,
        execution_factory=build_process_execution,
    )
