"""Integration test bindings for verification executor."""

from modules.verification.infrastructure import isolated_executor as _executor
from modules.verification.infrastructure.isolated_executor import (
    CgroupRun,
    ExecutionPolicy,
    FetchIdentity,
    Scope,
    cgroup_available,
    explicit_environment,
    namespaces_available,
    network_isolation_available,
    scoping_available,
    wrap_command,
)

__all__ = [
    "CgroupRun",
    "ExecutionPolicy",
    "FetchIdentity",
    "Scope",
    "cgroup_available",
    "cgroup_writer",
    "explicit_environment",
    "namespaces_available",
    "network_isolation_available",
    "patch_availability",
    "patch_cgroup_members",
    "patch_cgroup_procs_file",
    "patch_cgroup_removal",
    "patch_cgroup_writer",
    "scoping_available",
    "wrap_command",
]


def patch_availability(monkeypatch, *, namespaces=None, scoping=None, network=None):
    """Replace only the requested probes at the executor's call sites."""
    if namespaces is not None:
        monkeypatch.setattr(_executor, "namespaces_available", lambda: namespaces)
    if scoping is not None:
        monkeypatch.setattr(_executor, "scoping_available", lambda: scoping)
    if network is not None:
        monkeypatch.setattr(_executor, "network_isolation_available", lambda: network)


def cgroup_writer():
    """Capture the current writer before installing an observing or failing wrapper."""
    return _executor._write


def patch_cgroup_writer(monkeypatch, writer):
    monkeypatch.setattr(_executor, "_write", writer)


def patch_cgroup_removal(monkeypatch, remove):
    monkeypatch.setattr(_executor, "_rmdir", remove)


def patch_cgroup_members(monkeypatch, members):
    monkeypatch.setattr(CgroupRun, "_members", members)


def patch_cgroup_procs_file(monkeypatch, path):
    monkeypatch.setattr(CgroupRun, "procs_file", property(lambda self: path))
