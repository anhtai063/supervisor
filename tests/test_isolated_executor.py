"""MP-13-01: explicit environment, resource limits, descendant cleanup, filesystem scope, exported tree."""
import json
import os
import sys
import tempfile
import time

import pytest

from modules.bootstrap.infrastructure.postgres_migrations import migrate_postgres
from modules.verification.infrastructure.isolated_executor import ExecutionPolicy, explicit_environment, namespaces_available
from tests.gitrepo import Sandbox, command
from modules.bootstrap.infrastructure.process_execution import build_process_execution
from modules.verification.application.verifier import Verifier

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX resource limits and PID namespaces")


def verifier(sb, script, policy, *, timeout=20):
    sha = sb.commit({"t.py": script})
    return Verifier(sb.repo, "", command(sys.executable, "t.py"), timeout,
                    work_root=sb.work_root, policy=policy, execution_factory=build_process_execution), sha


def test_environment_is_built_from_names_not_filtered_from_a_copy(tmp_path, monkeypatch):
    sb = Sandbox(tmp_path)
    for name, value in {"AWS_SECRET_ACCESS_KEY": "x", "PGPASSWORD": "x", "SUPERVISOR_MANAGED_PROFILES": "x",
                        "SUPERVISOR_REVIEWER_TOKEN_OTHER": "x", "SUPERVISOR_ANYTHING_NEW": "x",
                        "RANDOM_API_KEY": "x", "GIT_ASKPASS": "x", "HOME": "/real/home",
                        "ALLOWED_FLAG": "yes"}.items():
        monkeypatch.setenv(name, value)
    script = "import json, os\nopen('seen.json', 'w').write(json.dumps(sorted(os.environ)))\nprint(json.dumps(dict(os.environ)))\n" \
             "assert os.environ['HOME'] != '/real/home' and os.environ['HOME'] == os.environ['TMPDIR']\n"
    policy = ExecutionPolicy(env_allow=("ALLOWED_FLAG",))
    v, sha = verifier(sb, script, policy)
    result = v.verify(sha)
    assert result.status == "pass", result
    seen = set(explicit_environment(policy, "/s", {**os.environ}))
    assert {"ALLOWED_FLAG", "PATH", "HOME", "TMPDIR"} <= seen
    assert not seen & {"AWS_SECRET_ACCESS_KEY", "PGPASSWORD", "SUPERVISOR_MANAGED_PROFILES", "RANDOM_API_KEY",
                       "SUPERVISOR_ANYTHING_NEW", "GIT_ASKPASS", "SUPERVISOR_REVIEWER_TOKEN_OTHER"}


@pytest.mark.parametrize("name", ["SUPERVISOR_TOKEN", "LLM_KEY", "PGPASSWORD", "AWS_X", "GIT_ASKPASS", "HOME",
                                  "TEST_PROJECT_REGISTRY_POSTGRES_DSN", "bad name", ""])
def test_policy_refuses_to_pass_credentials_or_scratch_names(name):
    with pytest.raises(ValueError):
        ExecutionPolicy(env_allow=(name,))


def _beating(path):
    """True while a descendant keeps touching the heartbeat file (PIDs inside a namespace are not host PIDs)."""
    before = path.stat().st_mtime_ns
    time.sleep(1.0)
    return path.stat().st_mtime_ns != before


def _daemon_script(beat, *, new_session, then_sleep=False):
    loop = ("import time, pathlib\n"
            f"p = pathlib.Path({str(beat)!r})\n"
            "while True:\n    p.write_text(str(time.time())); time.sleep(0.1)\n")
    return (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {loop!r}], start_new_session={new_session})\n"
        f"while not __import__('os').path.exists({str(beat)!r}): time.sleep(0.05)\n"
        + ("time.sleep(300)\n" if then_sleep else "")
    )


@posix_only
@pytest.mark.skipif(not namespaces_available(), reason="user and PID namespaces are unavailable")
def test_setsid_descendants_do_not_outlive_a_successful_run(tmp_path):
    sb = Sandbox(tmp_path)
    beat = tmp_path / "beat"
    v, sha = verifier(sb, _daemon_script(beat, new_session=True), ExecutionPolicy(require_namespaces=True))
    assert v.verify(sha).status == "pass"
    assert beat.exists() and not _beating(beat), "a setsid descendant survived the command"


@posix_only
@pytest.mark.skipif(not namespaces_available(), reason="user and PID namespaces are unavailable")
def test_setsid_descendants_do_not_outlive_a_timeout(tmp_path):
    sb = Sandbox(tmp_path)
    beat = tmp_path / "beat"
    v, sha = verifier(sb, _daemon_script(beat, new_session=True, then_sleep=True), ExecutionPolicy(), timeout=3)
    start = time.monotonic()
    assert v.verify(sha).timed_out and time.monotonic() - start < 15
    assert beat.exists() and not _beating(beat)


@posix_only
def test_process_group_descendants_are_killed_even_without_namespaces(tmp_path, monkeypatch):
    from modules.verification.infrastructure import isolated_executor
    monkeypatch.setattr(isolated_executor, "namespaces_available", lambda: False)
    sb = Sandbox(tmp_path)
    beat = tmp_path / "beat"
    v, sha = verifier(sb, _daemon_script(beat, new_session=False), ExecutionPolicy())
    assert v.verify(sha).status == "pass"
    assert beat.exists() and not _beating(beat), "same-group descendant survived a normal exit"


@posix_only
def test_file_size_limit_stops_runaway_output(tmp_path):
    sb = Sandbox(tmp_path)
    script = "with open('big.bin', 'wb') as f:\n    f.write(b'0' * (4 * 1024 * 1024))\n"
    v, sha = verifier(sb, script, ExecutionPolicy(max_file_mb=1))
    result = v.verify(sha)
    assert result.status == "fail" and result.phase == "test" and not result.timed_out
    ok, sha_ok = verifier(sb, script, ExecutionPolicy(max_file_mb=16))
    assert ok.verify(sha_ok).status == "pass"


@posix_only
def test_cpu_limit_ends_a_busy_loop_before_the_wall_clock(tmp_path):
    sb = Sandbox(tmp_path)
    v, sha = verifier(sb, "while True:\n    pass\n", ExecutionPolicy(cpu_slack_sec=0), timeout=3)
    start = time.monotonic()
    result = v.verify(sha)
    assert result.status == "fail" and time.monotonic() - start < 20


def test_require_namespaces_fails_closed_when_unavailable(tmp_path, monkeypatch):
    from modules.verification.infrastructure import isolated_executor
    monkeypatch.setattr(isolated_executor, "namespaces_available", lambda: False)
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n", ExecutionPolicy(require_namespaces=True))
    result = v.verify(sha)
    assert result.status == "error" and result.diagnostic()["code"] == "isolation_unavailable"
    assert not ran.exists(), "the command must not run without the required isolation"
    relaxed, sha2 = verifier(sb, "print('ok')\n", ExecutionPolicy())
    assert relaxed.verify(sha2).status == "pass"


def test_managed_profiles_accept_only_known_isolation_settings(tmp_path):
    dsn = os.environ.get("TEST_PROJECT_REGISTRY_POSTGRES_DSN")
    if not dsn:
        pytest.skip("A disposable PostgreSQL database is required")
    from uuid import uuid4
    from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
    from modules.project.domain.registration import ProjectRegistration
    from modules.project.infrastructure.project_registry import ProjectRegistry

    registry = ProjectRegistry(dsn)
    migrate_postgres(dsn)
    sb = Sandbox(tmp_path)
    project, workflow = uuid4(), uuid4()
    registry.register(ProjectRegistration(project, f"iso-{project}", "p", "", sb.origin, "main"), workflow)
    base = {"project_id": str(project), "workflow_id": str(workflow), "repo_path": sb.repo,
            "test_cmd": command(sys.executable, "check.py")}
    for isolation in ({"shell": True}, {"env_allow": ["SUPERVISOR_TOKEN"]}, {"max_file_mb": 0}, {"export_tree": "yes"}, "yes"):
        profile = tmp_path / "p.json"
        profile.write_text(json.dumps([{**base, "isolation": isolation}]), encoding="utf-8")
        with pytest.raises(ValueError):
            build_managed_router(dsn, str(profile))
    profile = tmp_path / "ok.json"
    profile.write_text(json.dumps([{**base, "isolation": {"env_allow": ["ALLOWED_FLAG"], "max_file_mb": 8, "scope_filesystem": True, "export_tree": True, "readonly_paths": [str(tmp_path.resolve())]}}]),
                       encoding="utf-8")
    build_managed_router(dsn, str(profile))


# ---------------------------------------------------------------- filesystem scope

from modules.verification.infrastructure.isolated_executor import scoping_available  # noqa: E402

scoped = pytest.mark.skipif(os.name == "nt" or not scoping_available(), reason="private mount namespaces unavailable")


def _scoped_policy(**kw):
    return ExecutionPolicy(scope_filesystem=True, require_namespaces=True, **kw)


@scoped
def test_scoped_command_cannot_see_other_projects_the_trusted_clone_or_the_host(tmp_path):
    other = tmp_path / "other-project"
    other.mkdir()
    (other / "secret.txt").write_text("other project data")
    home_marker = tmp_path / "service-home.txt"
    home_marker.write_text("service data")
    sb = Sandbox(tmp_path / "mine")
    script = f'''
import os
import sys
from pathlib import Path

def gone(path):
    return not os.path.exists(path)
git_pointer = open(".git").read().split("gitdir:")[1].strip() if os.path.isfile(".git") else None
assert gone({str(other / "secret.txt")!r}), "other project visible"
assert gone({str(home_marker)!r}), "service files visible"
assert gone({sb.repo!r}), "trusted clone visible"
assert gone({sb.origin!r}), "origin visible"
assert git_pointer is None or gone(git_pointer), "gitdir pointer reachable"
allowed_roots = {{"bin", "sbin", "lib", "lib64", "usr", "etc", "dev", "proc", "tmp", {tmp_path.parts[1]!r}}}
for interpreter_path in (Path(sys.executable), Path(sys.executable).resolve(), Path(sys.base_prefix)):
    allowed_roots.update(interpreter_path.parts[1:2])
assert set(os.listdir("/")) <= allowed_roots, os.listdir("/")
assert not os.access("/usr", os.W_OK) and not os.path.exists("/root")
open("created-in-worktree", "w").write("ok")
open(os.path.join(os.environ["HOME"], "scratch-ok"), "w").write("ok")
'''
    v, sha = verifier(sb, script, _scoped_policy())
    result = v.verify(sha)
    assert result.status == "pass", result.log_tail if hasattr(result, "log_tail") else result
    assert (tmp_path / "other-project" / "secret.txt").read_text() == "other project data"


@scoped
def test_offline_scoped_command_can_only_read_approved_dependency_paths(tmp_path):
    approved = tmp_path / "approved"
    approved.mkdir()
    dependency = approved / "fixture.txt"
    dependency.write_text("preinstalled")
    lockfile = tmp_path / "approved.lock"
    lockfile.write_text("pinned")
    foreign = tmp_path / "foreign.txt"
    foreign.write_text("other project")
    sb = Sandbox(tmp_path / "project")
    script = f"""
from pathlib import Path
import errno

for path, expected in ((Path({str(dependency)!r}), "preinstalled"), (Path({str(lockfile)!r}), "pinned")):
    assert path.read_text() == expected
    try:
        path.write_text("changed")
    except OSError as exc:
        assert exc.errno == errno.EROFS
    else:
        raise AssertionError("approved input is writable")
assert not Path({str(foreign)!r}).exists()
assert Path("/proc/net/route").read_text().splitlines()[1:] == []
"""
    policy = _scoped_policy(network="none", readonly_paths=(str(approved), str(lockfile)))
    v, sha = verifier(sb, script, policy)
    result = v.verify(sha)
    assert result.status == "pass", result
    assert dependency.read_text() == "preinstalled"
    assert lockfile.read_text() == "pinned"


@scoped
def test_scoped_command_gets_no_capabilities_and_cannot_change_mounts(tmp_path):
    sb = Sandbox(tmp_path)
    script = '''
import subprocess, re
caps = re.search(r"CapEff:\\s*(\\w+)", open("/proc/self/status").read()).group(1)
assert int(caps, 16) == 0, caps
assert subprocess.run(["mount", "-t", "tmpfs", "tmpfs", "/tmp"], capture_output=True).returncode != 0
'''
    v, sha = verifier(sb, script, _scoped_policy())
    assert v.verify(sha).status == "pass"


@scoped
def test_scoped_failures_are_reported_as_test_failures_and_cleanup_leaves_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    outer_run = tmp_path / "supervisor-wt-outer"
    outer_run.mkdir()
    sb = Sandbox(tmp_path / "nested")
    v, sha = verifier(sb, "raise SystemExit(3)\n", _scoped_policy())
    result = v.verify(sha)
    assert result.status == "fail" and result.phase == "test" and result.exit_code == 3
    assert sb.worktrees() == [f"worktree {sb.repo}"]
    assert os.listdir(sb.work_root) == []
    assert outer_run.is_dir()


@pytest.mark.parametrize("network", ["allow", "none"])
def test_required_scope_fails_closed_when_mount_namespaces_are_unavailable(tmp_path, monkeypatch, network):
    from modules.verification.infrastructure import isolated_executor
    monkeypatch.setattr(isolated_executor, "scoping_available", lambda: False)
    monkeypatch.setattr(isolated_executor, "network_isolation_available", lambda: True)
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    policy = ExecutionPolicy(scope_filesystem=True, require_namespaces=True, network=network)
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n", policy)
    result = v.verify(sha)
    assert result.diagnostic()["code"] == "isolation_unavailable" and not ran.exists()


def test_readonly_paths_must_exist_and_be_absolute(tmp_path):
    for bad in ("relative", "/", tmp_path.anchor, str(tmp_path / "missing"), "/tmp\nx"):
        with pytest.raises(ValueError):
            ExecutionPolicy(readonly_paths=(bad,))
    assert ExecutionPolicy(readonly_paths=(str(tmp_path),)).readonly_paths == (str(tmp_path),)


# ---------------------------------------------------------------- exported tree (no .git)

def _same_path(path):
    """Comparable form of a filesystem path. `git worktree list` prints forward slashes (and may use another
    drive-letter case or a long name for a short one) on Windows, while the fixture holds os.path-style paths."""
    return os.path.normcase(os.path.realpath(path))


def _registered_worktrees(sb):
    """Every worktree Git has registered for the trusted clone, normalized. Order and count are preserved."""
    return [_same_path(line[len("worktree "):]) for line in sb.worktrees()]


def test_default_policy_still_uses_a_git_worktree(tmp_path):
    sb = Sandbox(tmp_path)
    script = "import os\nassert os.path.isfile('.git') and open('.git').read().startswith('gitdir:')\n"
    v, sha = verifier(sb, script, ExecutionPolicy())
    assert v.verify(sha).status == "pass"


def test_exported_tree_can_be_built_from_a_bare_clone(tmp_path):
    sb = Sandbox(tmp_path)
    sha = sb.commit({"qa.py": "from pathlib import Path\nassert not Path('.git').exists()\n"})
    verifier = Verifier(sb.origin, "", command(sys.executable, "qa.py"), 20,
                        work_root=sb.work_root, policy=ExecutionPolicy(export_tree=True),
                        execution_factory=build_process_execution)
    result = verifier.verify(sha)
    assert (result.status, result.resolved_commit) == ("pass", sha)
    assert os.listdir(sb.work_root) == []


def test_exported_tree_has_the_commit_files_and_no_git_entry(tmp_path):
    sb = Sandbox(tmp_path)
    script = """
import os, subprocess
assert not os.path.lexists('.git'), 'a .git entry exists'
assert open('payload.txt').read() == 'committed content'
assert os.path.isfile('t.py') and os.path.isfile('check.py') and os.path.isfile('TASKS.md')
assert not os.path.lexists('export.index')
"""
    sha = sb.commit({"t.py": script, "payload.txt": "committed content"})
    sb.commit({"payload.txt": "a later commit must not leak into an earlier SHA"})
    v = Verifier(sb.repo, "", command(sys.executable, "t.py"), 20, work_root=sb.work_root,
                 policy=ExecutionPolicy(export_tree=True), execution_factory=build_process_execution)
    result = v.verify(sha)
    assert result.status == "pass" and result.resolved_commit == sha, result
    assert result.tasks_md and "task A" in result.tasks_md
    assert _registered_worktrees(sb) == [_same_path(sb.repo)], "the trusted clone must have no extra worktree"
    assert not os.listdir(sb.work_root)


def test_exported_tree_leaves_the_trusted_clone_untouched(tmp_path):
    from tests.gitrepo import git
    sb = Sandbox(tmp_path)
    v, sha = verifier(sb, "print('ok')\n", ExecutionPolicy(export_tree=True))
    git(sb.repo, "fetch", "-q")  # the trusted fetch is allowed to move remote refs; do it before the snapshot
    before = (git(sb.repo, "status", "--porcelain=v1"), git(sb.repo, "rev-parse", "HEAD"),
              git(sb.repo, "for-each-ref"), os.path.getmtime(os.path.join(sb.repo, ".git", "index")))
    assert v.verify(sha).status == "pass"
    index_mtime = os.path.getmtime(os.path.join(sb.repo, ".git", "index"))  # before `git status` can refresh it
    after = (git(sb.repo, "status", "--porcelain=v1"), git(sb.repo, "rev-parse", "HEAD"), git(sb.repo, "for-each-ref"))
    assert after == before[:3]
    assert index_mtime == before[3], "the clone's own index must not be rewritten"
    assert not os.path.exists(os.path.join(sb.repo, ".git", "worktrees"))


def test_exported_tree_cannot_reach_the_clone_through_git(tmp_path):
    sb = Sandbox(tmp_path)
    script = f"""
import subprocess, os
r = subprocess.run(['git', 'rev-parse', '--git-dir'], capture_output=True, text=True, cwd=os.getcwd(),
                   env={{**os.environ, 'GIT_CEILING_DIRECTORIES': os.path.dirname(os.getcwd())}})
assert r.returncode != 0, r.stdout
"""
    v, sha = verifier(sb, script, ExecutionPolicy(export_tree=True))
    result = v.verify(sha)
    assert result.status == "pass", result


def test_exported_tree_reports_test_failures_and_cleans_up(tmp_path):
    sb = Sandbox(tmp_path)
    v, sha = verifier(sb, "raise SystemExit(3)\n", ExecutionPolicy(export_tree=True))
    result = v.verify(sha)
    assert result.status == "fail" and result.phase == "test" and result.exit_code == 3
    assert result.diagnostic()["code"] == "test_failed"
    assert _registered_worktrees(sb) == [_same_path(sb.repo)] and not os.listdir(v.work_root)


@pytest.mark.parametrize("failing", ["read-tree", "checkout-index"])
def test_export_failure_blocks_the_command_and_leaves_nothing(tmp_path, monkeypatch, failing):
    from modules.verification.application.execution import CommandResult
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n", ExecutionPolicy(export_tree=True))
    real = v._git

    def flaky(args, extra_env=None):
        if failing in args:
            return CommandResult(128, "fatal: https://user:fixture-secret@git.invalid", False)
        return real(args, extra_env)

    monkeypatch.setattr(v, "_git", flaky)
    result = v.verify(sha)
    assert result.status == "error" and result.phase == "git"
    assert result.diagnostic()["code"] == "git_export_failed"
    assert "fixture-secret" not in repr(result) and "fixture-secret" not in repr(result.diagnostic())
    assert not ran.exists(), "the command must not run on a tree that was not exported"
    assert _registered_worktrees(sb) == [_same_path(sb.repo)] and not os.listdir(v.work_root)


def test_exported_tree_is_complete_even_when_the_clone_uses_sparse_checkout(tmp_path):
    from tests.gitrepo import git
    sb = Sandbox(tmp_path)
    git(sb.repo, "config", "core.sparseCheckout", "true")
    with open(os.path.join(sb.repo, ".git", "info", "sparse-checkout"), "w") as handle:
        handle.write("check.py\n")
    script = "import os\nassert os.path.isfile('build.py') and os.path.isfile('TASKS.md')\n"
    v, sha = verifier(sb, script, ExecutionPolicy(export_tree=True))
    assert v.verify(sha).status == "pass"


@scoped
def test_scoped_exported_tree_has_no_pointer_into_the_clone(tmp_path):
    sb = Sandbox(tmp_path)
    script = f"""
import os
assert not os.path.lexists('.git')
assert not os.path.exists({sb.repo!r}) and not os.path.exists({sb.origin!r})
open('created', 'w').write('ok')
"""
    v, sha = verifier(sb, script, _scoped_policy(export_tree=True))
    result = v.verify(sha)
    assert result.status == "pass", result
    assert _registered_worktrees(sb) == [_same_path(sb.repo)] and not os.listdir(sb.work_root)


def test_export_tree_flag_must_be_a_boolean():
    for bad in ("yes", 1, None):
        with pytest.raises(ValueError):
            ExecutionPolicy(export_tree=bad)
    assert ExecutionPolicy(export_tree=True).export_tree is True


# ---------------------------------------------------------------- network policy and process limit

def test_network_and_process_settings_are_validated():
    for bad in ({"network": "deny"}, {"network": True}, {"max_processes": 2}, {"max_processes": "9"}, {"max_processes": True}):
        with pytest.raises(ValueError):
            ExecutionPolicy(**bad)
    assert ExecutionPolicy(network="none", max_processes=64).network == "none"


def test_private_loopback_requires_scoped_namespace(monkeypatch):
    from modules.verification.infrastructure import isolated_executor

    with pytest.raises(ValueError, match="scoping and namespaces"):
        ExecutionPolicy(network="loopback")
    policy = ExecutionPolicy(network="loopback", scope_filesystem=True, require_namespaces=True)
    monkeypatch.setattr(isolated_executor, "network_isolation_available", lambda: True)
    assert isolated_executor.wrap_command(["true"], policy) is None
    scope = isolated_executor.Scope("/work", "/scratch", "/root")
    monkeypatch.setattr(isolated_executor, "scoping_available", lambda: False)
    assert isolated_executor.wrap_command(["true"], policy, scope) is None
    monkeypatch.setattr(isolated_executor, "scoping_available", lambda: True)
    args = isolated_executor.wrap_command(["true"], policy, scope)
    script = args[args.index("-c") + 1]
    assert "--net" in args
    assert script.index("ip link set dev lo up") < script.index("setpriv --no-new-privs")
    ordinary = ExecutionPolicy(network="none", scope_filesystem=True, require_namespaces=True)
    args = isolated_executor.wrap_command(["true"], ordinary, scope)
    assert "ip link set dev lo up" not in args[args.index("-c") + 1]


@posix_only
def test_private_network_blocks_a_local_listener_that_is_reachable_by_default(tmp_path):
    import socket
    from modules.verification.infrastructure.isolated_executor import network_isolation_available
    if not network_isolation_available():
        pytest.skip("private network namespaces are unavailable")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    port = server.getsockname()[1]
    try:
        sb = Sandbox(tmp_path)
        script = (f"import socket\ns = socket.socket(); s.settimeout(3)\n"
                  f"try:\n    s.connect(('127.0.0.1', {port}))\nexcept OSError:\n    raise SystemExit(0)\nraise SystemExit(7)\n")
        closed, sha = verifier(sb, script, ExecutionPolicy(network="none"))
        assert closed.verify(sha).status == "pass", "the private network must refuse the connection"
        open_, sha2 = verifier(sb, script, ExecutionPolicy())
        reachable = open_.verify(sha2)
        assert reachable.status == "fail" and reachable.exit_code == 7, "without the policy the listener is reachable"
    finally:
        server.close()



@posix_only
def test_private_loopback_is_usable_without_reaching_the_host(tmp_path):
    import socket

    from modules.verification.infrastructure.isolated_executor import network_isolation_available, scoping_available

    if not (network_isolation_available() and scoping_available()):
        assert not os.getenv("TEST_PREFLIGHT_REQUIRE_NAMESPACES"), "Linux namespace isolation unavailable"
        pytest.skip("private scoped network namespaces are unavailable")

    with socket.socket() as host:
        host.bind(("127.0.0.1", 0))
        host.listen()
        port = host.getsockname()[1]
        script = f"""
import socket

assert [name for _, name in socket.if_nameindex()] == ["lo"]
address = ("127.0.0.1", {port})
with socket.socket() as client:
    client.settimeout(2)
    assert client.connect_ex(address) != 0
with socket.socket() as listener, socket.socket() as client:
    listener.bind(address)
    listener.listen()
    client.settimeout(2)
    client.connect(address)
    server, _ = listener.accept()
    with server:
        client.sendall(b"private")
        assert server.recv(7) == b"private"
"""
        isolated, sha = verifier(Sandbox(tmp_path), script, ExecutionPolicy(
            network="loopback", scope_filesystem=True, require_namespaces=True, export_tree=True,
        ))
        assert isolated.verify(sha).status == "pass"


def test_network_restriction_fails_closed_when_unavailable(tmp_path, monkeypatch):
    from modules.verification.infrastructure import isolated_executor
    monkeypatch.setattr(isolated_executor, "network_isolation_available", lambda: False)
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n", ExecutionPolicy(network="none"))
    result = v.verify(sha)
    assert result.diagnostic()["code"] == "isolation_unavailable" and not ran.exists()


@posix_only
def test_process_limit_is_applied_to_the_command(tmp_path):
    sb = Sandbox(tmp_path)
    script = "import resource\nassert resource.getrlimit(resource.RLIMIT_NPROC)[0] == 4096\n"
    v, sha = verifier(sb, script, ExecutionPolicy(max_processes=4096))
    assert v.verify(sha).status == "pass"


# ---------------------------------------------------------------- trusted fetch identity

def _identity_files(tmp_path, mode=0o600):
    home = tmp_path / "fetch-home"
    home.mkdir()
    key, hosts = tmp_path / "id_fetch", tmp_path / "known_hosts"
    key.write_text("not a real key")
    hosts.write_text("git.example ssh-ed25519 AAAA")
    os.chmod(key, mode)
    return str(home), str(key), str(hosts)


def test_fetch_identity_validation(tmp_path):
    from modules.verification.infrastructure.isolated_executor import FetchIdentity
    home, key, hosts = _identity_files(tmp_path)
    FetchIdentity(home, key, hosts)
    for bad in ({"home": "relative"}, {"home": home, "ssh_key": key}, {"home": home, "known_hosts": hosts},
                {"home": home, "ssh_key": str(tmp_path / "missing"), "known_hosts": hosts},
                {"home": home, "git_config": home}):
        with pytest.raises(ValueError):
            FetchIdentity(**bad)


@posix_only
def test_fetch_identity_refuses_a_key_readable_by_others(tmp_path):
    from modules.verification.infrastructure.isolated_executor import FetchIdentity
    home, key, hosts = _identity_files(tmp_path, mode=0o644)
    with pytest.raises(ValueError):
        FetchIdentity(home, key, hosts)


def test_fetch_identity_applies_to_network_git_commands_only(tmp_path, monkeypatch):
    from modules.verification.infrastructure.isolated_executor import FetchIdentity
    from modules.verification.application.execution import CommandResult
    home, key, hosts = _identity_files(tmp_path)
    seen = {}
    v = Verifier(str(tmp_path), "", "t", 10, fetch_identity=FetchIdentity(home, key, hosts),
                 execution_factory=build_process_execution)
    monkeypatch.setattr(v, "_run", lambda args, cwd, timeout, env, **kw: seen.setdefault(args[3], dict(env)) and CommandResult(0, "", False))
    for sub in ("fetch", "ls-remote", "rev-parse", "worktree"):
        v._git([sub])
    for sub in ("fetch", "ls-remote"):
        env = seen[sub]
        assert env["HOME"] == home and env["GIT_CONFIG_NOSYSTEM"] == "1" and env["SSH_AUTH_SOCK"] == ""
        assert key in env["GIT_SSH_COMMAND"] and hosts in env["GIT_SSH_COMMAND"] and "IdentitiesOnly=yes" in env["GIT_SSH_COMMAND"]
    for sub in ("rev-parse", "worktree"):
        assert "GIT_SSH_COMMAND" not in seen[sub] and seen[sub].get("HOME") != home


def test_fetch_identity_never_reaches_untrusted_commands(tmp_path):
    from modules.verification.infrastructure.isolated_executor import FetchIdentity
    sb = Sandbox(tmp_path / "sb")
    home, key, hosts = _identity_files(tmp_path)
    script = ("import os\nassert not [k for k in os.environ if k.startswith(('GIT_', 'SSH_'))], sorted(os.environ)\n"
              f"assert os.environ['HOME'] != {home!r}\n")
    sha = sb.commit({"t.py": script})
    v = Verifier(sb.repo, "", command(sys.executable, "t.py"), 20, policy=ExecutionPolicy(export_tree=True),
                 fetch_identity=FetchIdentity(home, key, hosts), execution_factory=build_process_execution)
    assert v.verify(sha).status == "pass"


# ---------------------------------------------------------------- cgroup v2 limits (MP-13-01-A, task 1)

import shutil  # noqa: E402
import subprocess  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from modules.verification.infrastructure import isolated_executor  # noqa: E402
from modules.verification.infrastructure.isolated_executor import CgroupRun, cgroup_available  # noqa: E402


def fake_cgroup_parent(tmp_path, monkeypatch, *, controllers="memory pids cpu", delegated="memory pids"):
    """An ordinary directory shaped like a delegated cgroup v2 parent; removal is a plain tree delete.

    Kernel behaviour (limits enforced, kill, OOM) is NOT exercised by the fake; the real-cgroup tests below are.
    """
    parent = tmp_path / "delegated"
    parent.mkdir()
    (parent / "cgroup.controllers").write_text(controllers + "\n")
    (parent / "cgroup.subtree_control").write_text(delegated + "\n")
    monkeypatch.setattr(isolated_executor, "_rmdir", shutil.rmtree)
    # The fake `cgroup.procs` holds a stale pid of a finished command; never signal it.
    monkeypatch.setattr(CgroupRun, "_members", lambda self: [])
    return parent


def leaves(parent):
    return sorted(p.name for p in parent.iterdir() if p.is_dir())


def test_cgroup_settings_are_validated(tmp_path):
    parent = str(tmp_path)
    for bad in ({"cgroup_parent": parent},                                              # no limit requested
                {"cgroup_memory_mb": 256},                                              # limit without a parent
                {"cgroup_max_pids": 64},
                {"cgroup_parent": "relative/dir", "cgroup_memory_mb": 256},
                {"cgroup_parent": "/", "cgroup_memory_mb": 256},
                {"cgroup_parent": parent + "\n", "cgroup_memory_mb": 256},
                {"cgroup_parent": 7, "cgroup_memory_mb": 256},
                {"cgroup_parent": parent, "cgroup_memory_mb": 63},
                {"cgroup_parent": parent, "cgroup_memory_mb": "256"},
                {"cgroup_parent": parent, "cgroup_memory_mb": True},
                {"cgroup_parent": parent, "cgroup_max_pids": 7},
                {"cgroup_parent": parent, "cgroup_max_pids": True},
                {"cgroup_parent": parent, "cgroup_max_pids": 4_194_305}):
        with pytest.raises(ValueError):
            ExecutionPolicy(**bad)
    if os.name == "nt":
        with pytest.raises(ValueError, match="invalid cgroup parent"):
            ExecutionPolicy(cgroup_parent=parent, cgroup_memory_mb=512, cgroup_max_pids=128)
        return
    both = ExecutionPolicy(cgroup_parent=parent, cgroup_memory_mb=512, cgroup_max_pids=128)
    assert both.uses_cgroup and not ExecutionPolicy().uses_cgroup


@posix_only
def test_cgroup_availability_needs_every_requested_controller_delegated(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    both = ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256, cgroup_max_pids=64)
    assert cgroup_available(both) and not cgroup_available(ExecutionPolicy())
    (parent / "cgroup.subtree_control").write_text("memory\n")           # pids not delegated to children
    assert not cgroup_available(both)
    assert cgroup_available(ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256))
    (parent / "cgroup.controllers").write_text("cpu\n")                  # memory not offered by the kernel/parent
    assert not cgroup_available(ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256))
    (parent / "cgroup.controllers").unlink()                             # not a cgroup v2 directory at all
    assert not cgroup_available(both)
    assert not cgroup_available(ExecutionPolicy(cgroup_parent=str(tmp_path / "missing"), cgroup_max_pids=64))


@posix_only
def test_cgroup_leaf_exists_with_limits_while_the_command_runs_and_is_gone_afterwards(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    sb = Sandbox(tmp_path)
    script = ("import os, pathlib\n"
              f"leaves = [p for p in pathlib.Path({str(parent)!r}).iterdir() if p.is_dir()]\n"
              "assert len(leaves) == 1 and leaves[0].name.startswith('supervisor-run-'), leaves\n"
              "leaf = leaves[0]\n"
              "assert (leaf / 'memory.max').read_text() == str(256 * 1024 * 1024)\n"
              "assert (leaf / 'pids.max').read_text() == '64'\n"
              "assert int((leaf / 'cgroup.procs').read_text()) > 0  # joined before the command's first instruction\n")
    policy = ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256, cgroup_max_pids=64)
    v, sha = verifier(sb, script, policy)
    result = v.verify(sha)
    assert result.status == "pass", result
    assert leaves(parent) == [], "the leaf cgroup must be removed after the command"


@posix_only
def test_only_requested_limits_are_written(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    sb = Sandbox(tmp_path)
    script = ("import pathlib\n"
              f"leaf = next(p for p in pathlib.Path({str(parent)!r}).iterdir() if p.is_dir())\n"
              "assert (leaf / 'pids.max').read_text() == '32' and not (leaf / 'memory.max').exists()\n")
    v, sha = verifier(sb, script, ExecutionPolicy(cgroup_parent=str(parent), cgroup_max_pids=32))
    assert v.verify(sha).status == "pass"


@posix_only
@pytest.mark.parametrize("script,code", [("raise SystemExit(3)\n", "test_failed"), ("import time\ntime.sleep(60)\n", "test_timeout")])
def test_cgroup_leaf_is_removed_after_failure_and_timeout(tmp_path, monkeypatch, script, code):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    sb = Sandbox(tmp_path)
    policy = ExecutionPolicy(cgroup_parent=str(parent), cgroup_max_pids=64)
    v, sha = verifier(sb, script, policy, timeout=2)
    result = v.verify(sha)
    assert result.status == "fail" and result.diagnostic()["code"] == code
    assert leaves(parent) == []


@posix_only
@pytest.mark.parametrize("breakage", ["not_delegated", "no_parent"])
def test_cgroup_limits_fail_closed_when_unavailable_even_without_require_namespaces(tmp_path, monkeypatch, breakage):
    parent = fake_cgroup_parent(tmp_path, monkeypatch, delegated="" if breakage == "not_delegated" else "memory pids")
    if breakage == "no_parent":
        shutil.rmtree(parent)
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n",
                      ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256, require_namespaces=False))
    result = v.verify(sha)
    assert result.status == "error" and result.diagnostic()["code"] == "isolation_unavailable"
    assert not ran.exists(), "the command must not run without the requested limits"


@posix_only
def test_command_does_not_run_when_the_leaf_cannot_be_configured(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    real_write = isolated_executor._write

    def failing(path, value):
        if os.path.basename(path) == "memory.max":
            raise OSError("limit refused")
        real_write(path, value)

    monkeypatch.setattr(isolated_executor, "_write", failing)
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n",
                      ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256))
    assert v.verify(sha).status == "fail"
    assert not ran.exists() and leaves(parent) == []


@posix_only
def test_command_does_not_start_when_it_cannot_join_the_cgroup(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    monkeypatch.setattr(CgroupRun, "procs_file", property(lambda self: "/nonexistent-dir/cgroup.procs"))
    sb = Sandbox(tmp_path)
    ran = tmp_path / "ran"
    v, sha = verifier(sb, f"open({str(ran)!r}, 'w').write('x')\n",
                      ExecutionPolicy(cgroup_parent=str(parent), cgroup_max_pids=64))
    assert v.verify(sha).status == "fail"
    assert not ran.exists(), "a command that could not enter its cgroup must never execute"
    assert leaves(parent) == []


@posix_only
def test_cgroup_close_kills_remaining_members_and_removes_the_leaf(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    writes = []
    real_write = isolated_executor._write
    monkeypatch.setattr(isolated_executor, "_write", lambda path, value: (writes.append((os.path.basename(path), value)),
                                                                           real_write(path, value))[1])
    run = CgroupRun(ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256))
    straggler = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setattr(CgroupRun, "_members", lambda self: [straggler.pid] if straggler.poll() is None else [])
        assert run.close() is True
        assert straggler.wait(timeout=10) != 0, "the fallback sweep must SIGKILL a member that is still alive"
        assert ("cgroup.kill", "1") in writes
        assert leaves(parent) == [] and run.close() is True, "closing twice is harmless"
    finally:
        straggler.kill()
        straggler.wait()


@posix_only
def test_oom_kills_are_read_from_memory_events(tmp_path, monkeypatch):
    parent = fake_cgroup_parent(tmp_path, monkeypatch)
    run = CgroupRun(ExecutionPolicy(cgroup_parent=str(parent), cgroup_memory_mb=256))
    try:
        assert run.oom_kills() == 0
        (tmp_path / "delegated" / os.path.basename(run.path) / "memory.events").write_text(
            "low 0\nhigh 0\nmax 4\noom 1\noom_kill 3\n")
        assert run.oom_kills() == 3
    finally:
        run.close()


def test_managed_profile_accepts_cgroup_settings_and_rejects_bad_ones(tmp_path, monkeypatch):
    pytest.importorskip("psycopg")
    from modules.bootstrap.infrastructure import managed_runtime
    from uuid import uuid4

    sb = Sandbox(tmp_path)
    project, workflow = uuid4(), uuid4()

    class FakeRegistry:
        def __init__(self, dsn): pass
        def get_workflow(self, p, w):
            return SimpleNamespace(git_remote=sb.origin, git_branch="main")

    monkeypatch.setattr(managed_runtime, "ProjectRegistry", FakeRegistry)
    monkeypatch.setattr(managed_runtime, "migrate_postgres", lambda dsn: None)
    base = {"project_id": str(project), "workflow_id": str(workflow), "repo_path": sb.repo,
            "test_cmd": command(sys.executable, "check.py")}

    def build(isolation):
        profile = tmp_path / "p.json"
        profile.write_text(json.dumps([{**base, "isolation": isolation}]), encoding="utf-8")
        return managed_runtime.build_managed_router("unused", str(profile))

    for bad in ({"cgroup_memory_mb": 256}, {"cgroup_parent": str(tmp_path)}, {"cgroup_parent": "x", "cgroup_max_pids": 64},
                {"cgroup_parent": str(tmp_path), "cgroup_max_pids": "64"}, {"cgroup_limit": 1}):
        with pytest.raises(ValueError):
            build(bad)
    valid = {"cgroup_parent": str(tmp_path), "cgroup_memory_mb": 512, "cgroup_max_pids": 128}
    if os.name == "nt":
        with pytest.raises(ValueError, match="invalid cgroup parent"):
            build(valid)
        return
    router = build(valid)
    policy = next(iter(router._operations._executions.values())).verifier.policy
    assert (policy.cgroup_parent, policy.cgroup_memory_mb, policy.cgroup_max_pids) == (str(tmp_path), 512, 128)


# Real kernel enforcement. Needs a cgroup v2 directory delegated to the test user with the memory and pids
# controllers enabled for children (see deploy/README.md); otherwise these are SKIPPED, which is not a pass.
REAL_PARENT = os.environ.get("TEST_CGROUP_PARENT", "")


def _real_cgroup_usable() -> bool:
    if os.name == "nt" or not REAL_PARENT:
        return False
    return cgroup_available(ExecutionPolicy(cgroup_parent=REAL_PARENT, cgroup_memory_mb=64, cgroup_max_pids=16))


real_cgroup = pytest.mark.skipif(
    not _real_cgroup_usable(),
    reason="TEST_CGROUP_PARENT must name a delegated cgroup v2 directory with memory and pids enabled")


@real_cgroup
def test_real_cgroup_memory_limit_kills_the_whole_tree(tmp_path):
    sb = Sandbox(tmp_path)
    hog = "data = bytearray(400 * 1024 * 1024)\nfor i in range(0, len(data), 4096):\n    data[i] = 1\n"
    free, sha = verifier(sb, hog, ExecutionPolicy())
    assert free.verify(sha).status == "pass", "control: the same program passes without the cgroup limit"
    limited, sha2 = verifier(sb, hog, ExecutionPolicy(cgroup_parent=REAL_PARENT, cgroup_memory_mb=128))
    result = limited.verify(sha2)
    assert result.status == "fail" and result.diagnostic()["code"] == "test_failed"
    assert [p for p in os.listdir(REAL_PARENT) if p.startswith("supervisor-run-")] == []


@real_cgroup
def test_real_cgroup_pids_limit_caps_the_whole_tree_not_just_one_user(tmp_path):
    sb = Sandbox(tmp_path)
    script = ("import subprocess, sys\nkids = []\n"
              "try:\n    for _ in range(64):\n        kids.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)']))\n"
              "except OSError:\n    pass\n"
              "n = len(kids)\nfor k in kids:\n    k.kill()\n"
              "raise SystemExit(0 if n < 40 else 9)\n")
    v, sha = verifier(sb, script, ExecutionPolicy(cgroup_parent=REAL_PARENT, cgroup_max_pids=24))
    assert v.verify(sha).status == "pass", "the fork storm must be stopped by pids.max"
