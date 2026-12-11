"""Policy for running untrusted repository commands (build and test).

Trusted Git work stays in verifier.py. This module only decides what an untrusted
command may inherit: an explicit environment, a private scratch directory, POSIX
resource limits and a process-tree that cannot outlive the command.

Optional filesystem scoping (POSIX): the command sees a private root holding only read-only system
directories, approved read-only paths, its worktree and scratch directory. Optional exported tree
(all platforms): the command runs on a plain copy of the commit with no `.git` entry, so it holds no
pointer into the trusted clone. Optional private network (POSIX) and a per-user process limit. Optional cgroup v2 limits (Linux): a per-command leaf
cgroup under an operator-delegated directory caps memory and process count for the whole process tree. Not provided
here: Windows filesystem scoping and memory/process limits.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# Names an untrusted command may inherit. Everything else is dropped.
_POSIX_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "PYTHONUTF8", "PYTHONIOENCODING")
_WINDOWS_ENV = _POSIX_ENV + ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE",
                             "NUMBER_OF_PROCESSORS", "OS")
_FORBIDDEN_PREFIXES = ("SUPERVISOR_", "LLM_", "TEST_PROJECT_", "NOTIFY_", "PG", "DATABASE_", "AWS_", "GIT_")
_SCRATCH_NAMES = ("HOME", "TMPDIR", "TEMP", "TMP", "USERPROFILE", "XDG_CACHE_HOME", "XDG_CONFIG_HOME")


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    """Operator-approved limits for one workflow's build and test commands."""
    env_allow: tuple[str, ...] = ()       # extra variable names copied from the service environment
    max_file_mb: int = 1024               # largest file one process may write (RLIMIT_FSIZE)
    open_files: int = 1024                # RLIMIT_NOFILE
    memory_mb: int | None = None          # RLIMIT_AS; off by default (address space is not RSS)
    cpu_slack_sec: int = 5                # RLIMIT_CPU = wall timeout + slack
    require_namespaces: bool = False      # fail closed when a private PID namespace is unavailable
    scope_filesystem: bool = False        # private root: read-only system dirs, worktree and scratch only
    readonly_paths: tuple[str, ...] = ()  # extra absolute paths exposed read-only (interpreters, caches)
    export_tree: bool = False             # run on an exported copy of the commit: no .git, no link to the clone
    network: str = "allow"                # "none": private namespace with lo down. "loopback": private lo only.
    max_processes: int | None = None      # RLIMIT_NPROC, counted per user id (shared with the service user)
    cgroup_parent: str | None = None      # delegated cgroup v2 directory; a leaf per command is created under it
    cgroup_memory_mb: int | None = None   # memory.max of the leaf (whole tree, swap off); needs cgroup_parent
    cgroup_max_pids: int | None = None    # pids.max of the leaf (whole tree, unlike RLIMIT_NPROC); needs cgroup_parent

    def __post_init__(self):
        for name in self.env_allow:
            if (not isinstance(name, str) or not name.isidentifier() or name.upper() in _SCRATCH_NAMES
                    or name.upper().startswith(_FORBIDDEN_PREFIXES)):
                raise ValueError("environment name is not allowed for untrusted commands")
        if type(self.export_tree) is not bool or type(self.scope_filesystem) is not bool \
                or type(self.require_namespaces) is not bool:
            raise ValueError("invalid isolation flag")
        if self.network not in ("allow", "none", "loopback"):
            raise ValueError("invalid network policy")
        if self.network == "loopback" and not (self.scope_filesystem and self.require_namespaces):
            raise ValueError("private loopback requires filesystem scoping and namespaces")
        if self.max_processes is not None and (type(self.max_processes) is not int or not 8 <= self.max_processes <= 1_048_576):
            raise ValueError("invalid process limit")
        if self.cgroup_memory_mb is not None and (type(self.cgroup_memory_mb) is not int
                                                  or not 64 <= self.cgroup_memory_mb <= 16_777_216):
            raise ValueError("invalid cgroup memory limit")
        if self.cgroup_max_pids is not None and (type(self.cgroup_max_pids) is not int
                                                 or not 8 <= self.cgroup_max_pids <= 4_194_304):
            raise ValueError("invalid cgroup process limit")
        if self.cgroup_parent is not None:
            if (os.name == "nt" or not isinstance(self.cgroup_parent, str) or not os.path.isabs(self.cgroup_parent)
                    or self.cgroup_parent == os.sep or "\n" in self.cgroup_parent or "\0" in self.cgroup_parent
                    or self.cgroup_memory_mb is None and self.cgroup_max_pids is None):
                raise ValueError("invalid cgroup parent")
        elif self.cgroup_memory_mb is not None or self.cgroup_max_pids is not None:
            raise ValueError("cgroup limits need cgroup_parent")
        if type(self.max_file_mb) is not int or not 1 <= self.max_file_mb <= 1_048_576:
            raise ValueError("invalid max file size")
        if type(self.open_files) is not int or not 16 <= self.open_files <= 1_048_576:
            raise ValueError("invalid open file limit")
        if self.memory_mb is not None and (type(self.memory_mb) is not int or self.memory_mb < 64):
            raise ValueError("invalid memory limit")
        if type(self.cpu_slack_sec) is not int or self.cpu_slack_sec < 0:
            raise ValueError("invalid CPU slack")
        for path in self.readonly_paths:
            if not isinstance(path, str) or "\n" in path or "\0" in path:
                raise ValueError("invalid read-only path")
            candidate = Path(path)
            if not candidate.is_absolute() or candidate.parent == candidate or not candidate.exists():
                raise ValueError("invalid read-only path")

    @property
    def uses_cgroup(self) -> bool:
        return self.cgroup_parent is not None


@dataclass(frozen=True, slots=True)
class FetchIdentity:
    """Credentials for the trusted Git fetch only. Untrusted commands never receive them.

    `home` is a private directory (Git config, credential store) used instead of the service user's home.
    With `ssh_key`, SSH uses only that key and only the hosts in `known_hosts` (no prompts, no agent).
    """
    home: str
    ssh_key: str | None = None
    known_hosts: str | None = None
    git_config: str | None = None

    def __post_init__(self):
        paths = {"home": self.home, "ssh_key": self.ssh_key, "known_hosts": self.known_hosts, "git_config": self.git_config}
        for name, path in paths.items():
            if path is None:
                continue
            ok = isinstance(path, str) and os.path.isabs(path) and "\0" not in path and "\n" not in path
            if not ok or not (os.path.isdir(path) if name == "home" else os.path.isfile(path)):
                raise ValueError(f"invalid fetch identity {name}")
        if (self.ssh_key is None) != (self.known_hosts is None):
            raise ValueError("fetch identity needs both ssh_key and known_hosts")
        if self.ssh_key is not None and os.name != "nt" and os.stat(self.ssh_key).st_mode & 0o077:
            raise ValueError("fetch identity ssh_key must not be readable by group or others")


def fetch_environment(identity: FetchIdentity) -> dict[str, str]:
    """Environment overrides for a network Git command run with the fetch identity."""
    env = {"HOME": identity.home, "USERPROFILE": identity.home, "XDG_CONFIG_HOME": identity.home,
           "GIT_CONFIG_GLOBAL": identity.git_config or os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0"}
    if identity.ssh_key is not None:
        quote = subprocess.list2cmdline if os.name == "nt" else shlex.join
        env["GIT_SSH_COMMAND"] = quote(["ssh", "-i", identity.ssh_key, "-o", "IdentitiesOnly=yes",
                                        "-o", "UserKnownHostsFile=" + identity.known_hosts,
                                        "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"])
        env["SSH_AUTH_SOCK"] = ""
    return env


def explicit_environment(policy: ExecutionPolicy, scratch: str, source=None) -> dict[str, str]:
    """Build the whole environment from names, never by filtering a copy of the service environment."""
    source = os.environ if source is None else source
    names = (_WINDOWS_ENV if os.name == "nt" else _POSIX_ENV) + tuple(policy.env_allow)
    env = {name: source[name] for name in names if name in source}
    for name in _SCRATCH_NAMES:
        env[name] = scratch
    env.setdefault("PATH", os.defpath)
    return env


@lru_cache(maxsize=1)
def namespaces_available() -> bool:
    """True when a private user+PID namespace can be created and kills leftovers when its init exits."""
    if os.name == "nt":
        return False
    try:
        probe = subprocess.run(_NAMESPACE_PREFIX + ["true"], capture_output=True, timeout=10,
                               stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


_NAMESPACE_PREFIX = ["unshare", "--user", "--map-current-user", "--pid", "--fork", "--kill-child", "--"]


def _prefix(net: bool) -> list[str]:
    """Namespace prefix; `net` adds a private network namespace (no route to anything, loopback down)."""
    return _NAMESPACE_PREFIX[:-1] + ["--net", "--"] if net else list(_NAMESPACE_PREFIX)


@lru_cache(maxsize=1)
def network_isolation_available() -> bool:
    if os.name == "nt":
        return False
    try:
        probe = subprocess.run(_prefix(True) + ["true"], capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


@dataclass(frozen=True, slots=True)
class Scope:
    workdir: str    # worktree, writable, keeps its absolute path inside the private root
    scratch: str    # HOME/TMPDIR, writable
    root: str       # empty host directory used as the mount point of the private root


_SYSTEM_DIRS = ("bin", "sbin", "lib", "lib64", "usr")
_ETC_FILES = ("ld.so.cache", "ld.so.conf", "resolv.conf", "passwd", "group", "localtime", "nsswitch.conf",
              "hosts", "ssl", "ca-certificates", "alternatives")
# Positional arguments: root workdir scratch count ro... -- command...
_SCOPE_SCRIPT = r"""
set -e
R=$1; W=$2; S=$3; N=$4; shift 4
mkdir -p "$R"; mount -t tmpfs tmpfs "$R"
roitem() {
  if [ -d "$1" ]; then mkdir -p "$R$1"; else mkdir -p "$R$(dirname "$1")"; touch "$R$1"; fi
  mount --bind "$1" "$R$1"
  mount -o remount,bind,ro "$R$1"
}
mkdir -p "$R/proc" "$R/dev" "$R/tmp"; mount -t proc proc "$R/proc"; mount -t tmpfs tmpfs "$R/tmp"
for n in null zero urandom random full; do touch "$R/dev/$n"; mount --bind "/dev/$n" "$R/dev/$n"; done
for d in %(system)s; do
  if [ -L "/$d" ]; then ln -s "$(readlink "/$d")" "$R/$d"; elif [ -d "/$d" ]; then roitem "/$d"; fi
done
mkdir -p "$R/etc"; for f in %(etc)s; do if [ -e "/etc/$f" ]; then roitem "/etc/$f"; fi; done
i=0; while [ "$i" -lt "$N" ]; do roitem "$1"; shift; i=$((i+1)); done
shift
mkdir -p "$R$W" "$R$S"; mount --bind "$W" "$R$W"; mount --bind "$S" "$R$S"
mkdir -p "$R/.old"; cd "$R"; pivot_root . .old; umount -l /.old; rmdir /.old
cd "$W"
exec setpriv --no-new-privs --bounding-set=-all --inh-caps=-all -- "$@"
""" % {"system": " ".join(_SYSTEM_DIRS), "etc": " ".join(_ETC_FILES)}


def _interpreter_paths(args: list[str], env: dict[str, str]) -> list[str]:
    """Directories the command's interpreter needs: the install prefix of args[0] and of a venv's base."""
    exe = shutil.which(args[0], path=env.get("PATH")) if args else None
    if not exe:
        return []
    paths = [os.path.dirname(os.path.dirname(os.path.realpath(exe)))]
    prefix = os.path.dirname(os.path.dirname(os.path.abspath(exe)))
    cfg = os.path.join(prefix, "pyvenv.cfg")
    if os.path.isfile(cfg):
        paths.append(prefix)
        with open(cfg, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                key, _, value = line.partition("=")
                if key.strip() == "home" and value.strip():
                    paths.append(os.path.dirname(value.strip()))
    return [p for p in paths if p != os.sep]


def _scope_prefix(scope: Scope, extra: list[str], net: bool = False, *, loopback: bool = False) -> list[str]:
    unique = list(dict.fromkeys(p for p in extra if p and not any(p == d or p.startswith(d + "/")
                                                                 for d in ("/usr", "/bin", "/sbin", "/lib", "/lib64"))))
    prefix = _prefix(net or loopback)[:-1]
    # mount needs UID 0 in the new user namespace. This maps back to the
    # service UID outside it, and the launcher drops capabilities before exec.
    prefix[prefix.index("--map-current-user")] = "--map-root-user"
    # Initialize only lo in the fresh network namespace before dropping every capability.
    script = "set -e\nip link set dev lo up\n" + _SCOPE_SCRIPT if loopback else _SCOPE_SCRIPT
    return prefix + ["--mount", "--", "sh", "-c", script, "sh", scope.root, scope.workdir,
                     scope.scratch, str(len(unique)), *unique, "--"]


@lru_cache(maxsize=1)
def scoping_available() -> bool:
    import tempfile

    if os.name == "nt" or not namespaces_available():
        return False
    with tempfile.TemporaryDirectory() as base:
        work, scratch = os.path.join(base, "w"), os.path.join(base, "s")
        os.mkdir(work)
        os.mkdir(scratch)
        scope = Scope(work, scratch, os.path.join(base, "r"))
        try:
            probe = subprocess.run(_scope_prefix(scope, []) + ["true"], capture_output=True, timeout=20,
                                   stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return False
        return probe.returncode == 0


def wrap_command(args: list[str], policy: ExecutionPolicy, scope: Scope | None = None,
                 env: dict[str, str] | None = None) -> list[str] | None:
    """Prefix the command with a private PID namespace (and private root), or None when required but missing.

    A requested network restriction or cgroup limit never degrades: when it cannot be set up the command is not run.
    """
    if policy.uses_cgroup and not cgroup_available(policy):
        return None  # requested resource limits never degrade
    net = policy.network != "allow"
    if net and not network_isolation_available():
        return None
    wanted_scope = policy.scope_filesystem and scope is not None
    if wanted_scope and scoping_available():
        extra = [*policy.readonly_paths, *_interpreter_paths(args, env or {})]
        return _scope_prefix(scope, extra, net, loopback=policy.network == "loopback") + args
    if (wanted_scope and policy.require_namespaces) or policy.network == "loopback":
        return None
    if net or namespaces_available():
        return _prefix(net) + args
    return None if policy.require_namespaces else args


_CGROUP_PREFIX = "supervisor-run-"
_CGROUP_REAP_SEC = 5.0
_rmdir = os.rmdir  # indirection so tests can run against an ordinary directory tree


def _read(path: str) -> str:
    with open(path, encoding="ascii", errors="replace") as handle:
        return handle.read()


def _write(path: str, value: str) -> None:
    with open(path, "w", encoding="ascii") as handle:
        handle.write(value)


def cgroup_available(policy: ExecutionPolicy) -> bool:
    """True when a leaf cgroup with every requested limit can be created under the delegated parent.

    Needs cgroup v2, a writable parent directory and the requested controllers already enabled for its children
    (`cgroup.subtree_control`). Nothing is created or changed here.
    """
    if not policy.uses_cgroup or os.name == "nt":
        return False
    needed = set()
    if policy.cgroup_memory_mb is not None:
        needed.add("memory")
    if policy.cgroup_max_pids is not None:
        needed.add("pids")
    parent = policy.cgroup_parent
    try:
        if not os.path.isdir(parent) or not os.access(parent, os.W_OK | os.X_OK):
            return False
        available = set(_read(os.path.join(parent, "cgroup.controllers")).split())
        delegated = set(_read(os.path.join(parent, "cgroup.subtree_control")).split())
    except OSError:
        return False
    return needed <= available and needed <= delegated


class CgroupRun:
    """One leaf cgroup holding one untrusted command and all of its descendants.

    The leaf is created with its limits before the command starts, the command is moved into it before `exec`
    (see `posix_limits`), and `close()` kills every remaining member and removes the leaf. Creation failure is an
    error, never a silent run without limits. Nothing about the host's cgroup tree is logged or returned.
    """

    def __init__(self, policy: ExecutionPolicy):
        if not cgroup_available(policy):
            raise OSError("cgroup limits unavailable")
        self.path = os.path.join(policy.cgroup_parent, _CGROUP_PREFIX + uuid.uuid4().hex)
        os.mkdir(self.path, 0o755)
        try:
            if policy.cgroup_memory_mb is not None:
                _write(os.path.join(self.path, "memory.max"), str(policy.cgroup_memory_mb * 1024 * 1024))
                for name, value in (("memory.swap.max", "0"), ("memory.oom.group", "1")):
                    if os.path.exists(os.path.join(self.path, name)):  # absent on older kernels or swap-less builds
                        _write(os.path.join(self.path, name), value)
            if policy.cgroup_max_pids is not None:
                _write(os.path.join(self.path, "pids.max"), str(policy.cgroup_max_pids))
        except OSError:
            self.close()
            raise

    @property
    def procs_file(self) -> str:
        return os.path.join(self.path, "cgroup.procs")

    def oom_kills(self) -> int:
        """Number of OOM kills inside the leaf (0 when the kernel does not report it)."""
        try:
            for line in _read(os.path.join(self.path, "memory.events")).splitlines():
                key, _, value = line.partition(" ")
                if key == "oom_kill":
                    return int(value)
        except (OSError, ValueError):
            pass
        return 0

    def _members(self) -> list[int]:
        try:
            return [int(token) for token in _read(self.procs_file).split()]
        except (OSError, ValueError):
            return []

    def close(self) -> bool:
        """Kill all members, wait (bounded) for the leaf to empty and remove it. True when it is gone."""
        import signal

        if os.path.isdir(self.path):
            try:
                _write(os.path.join(self.path, "cgroup.kill"), "1")  # kernel 5.14+: atomic for the whole tree
            except OSError:
                pass
            deadline = time.monotonic() + _CGROUP_REAP_SEC
            while True:
                for pid in self._members():  # fallback, and a sweep for anything forked meanwhile
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                try:
                    _rmdir(self.path)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
        return not os.path.exists(self.path)


def posix_limits(policy: ExecutionPolicy, timeout_sec: float, cgroup: CgroupRun | None = None):
    """Return a function for Popen(preexec_fn=...) that applies the policy's rlimits and joins the cgroup.

    Joining happens before `exec`, so no instruction of the command runs outside its limits. If it fails the
    command does not start.
    """
    import resource

    cpu = int(timeout_sec) + policy.cpu_slack_sec
    pairs = [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, cpu),
             (resource.RLIMIT_FSIZE, policy.max_file_mb * 1024 * 1024),
             (resource.RLIMIT_NOFILE, policy.open_files)]
    if policy.memory_mb is not None:
        pairs.append((resource.RLIMIT_AS, policy.memory_mb * 1024 * 1024))
    if policy.max_processes is not None:
        pairs.append((resource.RLIMIT_NPROC, policy.max_processes))

    procs = cgroup.procs_file if cgroup is not None else None

    def apply() -> None:
        if procs is not None:
            with open(procs, "w", encoding="ascii") as handle:
                handle.write(str(os.getpid()))
        for kind, value in pairs:
            hard = resource.getrlimit(kind)[1]
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(kind, (value, value))
    return apply
