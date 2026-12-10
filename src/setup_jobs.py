"""Durable, explicitly enabled onboarding jobs. No project code execution."""
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from uuid import uuid4
from urllib.parse import urlsplit

from environment_catalog import EnvironmentError, probe_env


@dataclass(frozen=True)
class JobLimits:
    """Bounds for one setup job. Every value has a hard range; a bad setting stops the worker at start (exit 2)
    instead of silently running unbounded. `max_memory_bytes` 0 means no address-space limit (opt-in: Git maps
    large packs, so a tight value can break big clones)."""
    timeout_sec: float = 120.0           # wall clock per command
    max_output_bytes: int = 8 * 1024 ** 2   # stdout kept from a command
    max_repo_bytes: int = 2 * 1024 ** 3     # size of the clone on disk, and RLIMIT_FSIZE for Git
    max_memory_bytes: int = 0
    max_queued: int = 20                 # queued jobs across all projects

    @classmethod
    def from_env(cls, env):
        def number(name, default, low, high, kind=int):
            raw = str(env.get(name, '')).strip()
            if not raw:
                return default
            try:
                value = kind(raw)
            except ValueError:
                raise ValueError(name) from None
            if not low <= value <= high:
                raise ValueError(name)
            return value
        memory = number('SUPERVISOR_SETUP_MAX_MEMORY_BYTES', 0, 0, 1 << 40)
        if memory and memory < 128 * 1024 ** 2:
            raise ValueError('SUPERVISOR_SETUP_MAX_MEMORY_BYTES')
        return cls(timeout_sec=number('SUPERVISOR_SETUP_JOB_TIMEOUT_SEC', 120.0, 5.0, 600.0, float),
                   max_output_bytes=number('SUPERVISOR_SETUP_MAX_OUTPUT_BYTES', 8 * 1024 ** 2, 65536, 256 * 1024 ** 2),
                   max_repo_bytes=number('SUPERVISOR_SETUP_MAX_REPO_BYTES', 2 * 1024 ** 3, 1024 ** 2, 100 * 1024 ** 3),
                   max_memory_bytes=memory,
                   max_queued=number('SUPERVISOR_SETUP_MAX_QUEUED', 20, 1, 1000))


class QueueFull(ValueError):
    """Too many jobs are waiting; the caller should retry later."""


QUEUE_LOCK = 1733795860  # serializes the queue-size check across projects (transaction-level advisory lock)


def queue_limit(env):
    """Queue cap for the API process: a bad setting falls back to the default rather than blocking onboarding."""
    try:
        return JobLimits.from_env(env).max_queued
    except ValueError:
        return JobLimits.max_queued


def enqueue(db, project, step, max_queued=None):
    if type(step) is not int or step not in (2, 3, 4, 6):
        raise ValueError('step not implemented')
    rows = db.execute('SELECT step,state,revision FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE',(project,)).fetchall()
    if len(rows)!=8 or any(s!='passed' for n,s,r in rows if n<step):
        raise ValueError('previous steps incomplete')
    _, state, revision = rows[step-1]
    if state not in ('pending','failed'):
        raise ValueError('step unavailable')
    if step == 4 and not db.execute("SELECT 1 FROM project_environment_profiles WHERE project_id=%s", (project,)).fetchone():
        raise ValueError('environment profile required')
    if step == 6 and not db.execute("SELECT 1 FROM portal_workflow_activation WHERE project_id=%s", (project,)).fetchone():
        raise ValueError('agent configuration required')
    # A project may have one active job; a step invalidated mid-run can look pending while its old job still runs.
    if db.execute("SELECT 1 FROM setup_jobs WHERE project_id=%s AND state IN ('queued','running')",(project,)).fetchone():
        raise ValueError('job active')
    # Lock order: this project's steps (above), then the queue lock; nothing takes them the other way round.
    db.execute('SELECT pg_advisory_xact_lock(%s)',(QUEUE_LOCK,))
    cap = queue_limit(os.environ) if max_queued is None else max_queued
    if db.execute("SELECT count(*) FROM setup_jobs WHERE state='queued'").fetchone()[0] >= cap:
        raise QueueFull('queue full')
    job = uuid4()
    db.execute("INSERT INTO setup_jobs(id,project_id,step,revision,state) VALUES (%s,%s,%s,%s,'queued')",(job,project,step,revision))
    db.execute("UPDATE project_setup_steps SET state='running' WHERE project_id=%s AND step=%s",(project,step))
    return str(job)


def _lock_steps(db, project):
    # Same lock order everywhere: project steps first, then jobs. Prevents deadlocks between
    # enqueue, cancel, invalidate and worker completion.
    db.execute('SELECT step FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE',(project,)).fetchall()


def cancel(db, project, job):
    """Cancel a job. Returns 'cancelled' for a queued job (final at once) or 'cancelling' for a running one.

    A running job is only *asked* to stop: the durable request is stored and the worker, which owns the
    process, terminates it cooperatively. From the moment this returns 'cancelling' the job can no longer
    end as 'passed' (see process_next). Repeating the request is harmless. Raises LookupError if the job is
    not in the project and ValueError if it already finished."""
    from psycopg.types.json import Jsonb
    _lock_steps(db, project)
    row = db.execute("UPDATE setup_jobs SET state='failed',finished_at=now(),evidence=%s WHERE id=%s AND project_id=%s AND state='queued' RETURNING step,revision",
                     (Jsonb({'error':'cancelled'}),job,project)).fetchone()
    if row:
        step, revision = row
        db.execute("UPDATE project_setup_steps SET state='pending' WHERE project_id=%s AND step=%s AND revision=%s AND state='running'",(project,step,revision))
        return 'cancelled'
    if db.execute("UPDATE setup_jobs SET cancel_requested_at=COALESCE(cancel_requested_at,now()) WHERE id=%s AND project_id=%s AND state='running' RETURNING 1",(job,project)).fetchone():
        return 'cancelling'
    if db.execute('SELECT 1 FROM setup_jobs WHERE id=%s AND project_id=%s',(job,project)).fetchone():
        raise ValueError('job is not active')
    raise LookupError('job not found')


def cancel_queued(db, project, from_step):
    """After invalidation, drop queued jobs whose result could no longer be accepted."""
    from psycopg.types.json import Jsonb
    return db.execute("UPDATE setup_jobs SET state='failed',finished_at=now(),evidence=%s WHERE project_id=%s AND state='queued' AND step>=%s",
                      (Jsonb({'error':'invalidated'}),project,from_step)).rowcount


def jobs(db, project):
    rows = db.execute("""
        SELECT id, step, state, evidence, cancel_requested_at IS NOT NULL,
               revision, created_at, finished_at
        FROM setup_jobs WHERE project_id=%s ORDER BY created_at DESC, id DESC LIMIT 50
    """, (project,))
    return [
        dict(id=str(ident), step=step, state=state, evidence=evidence, cancel_requested=cancelled,
             revision=revision, created_at=created.isoformat(), finished_at=finished.isoformat() if finished else None)
        for ident, step, state, evidence, cancelled, revision, created, finished in rows
    ]


def discover(names):
    names = {PurePosixPath(name).name for name in names}
    return {'python': bool(names & {'requirements.txt', 'pyproject.toml'}),
            'node': 'package.json' in names,
            'dotnet': any(n.endswith(('.csproj','.sln','.slnx')) for n in names),
            'agents': 'AGENTS.md' in names,
            'commands_verified': False}


class JobCancelled(Exception):
    """The running job was asked to stop. Deliberately not an OSError/ValueError/SubprocessError."""


class JobLimitExceeded(Exception):
    """A bound was hit. `code` is a fixed word ('timeout', 'output_limit', 'size_limit'): it is all that is stored,
    never command output, paths or exception text."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


_ctx = threading.local()
_CANCEL_POLL_SEC = 0.5   # how often a running command looks at the durable cancel request
_TERM_GRACE_SEC = 3.0    # SIGTERM to the whole process group, then SIGKILL


def cancel_requested():
    """True when the job being executed by this thread has a cancel request. Only meaningful inside process_next."""
    check = getattr(_ctx, 'check', None)
    return bool(check and check())


def raise_if_cancelled():
    if cancel_requested():
        raise JobCancelled()


def _terminate_tree(proc):
    """Stop a command and every descendant, then reap it. Never raises."""
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
    else:
        # The command leads its own process group (start_new_session), so descendants share the group id.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        deadline = time.monotonic() + _TERM_GRACE_SEC
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # stragglers that ignored SIGTERM or outlived the leader
        except (ProcessLookupError, PermissionError):
            pass
    try:
        proc.wait(timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _limits():
    return getattr(_ctx, 'limits', None) or JobLimits()


def _tree_size(path, cap):
    """Bytes under path (symlinks not followed); stops as soon as the total passes cap."""
    total, stack = 0, [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
                        if total > cap:
                            return total
        except OSError:
            continue
    return total


def _rlimits(limits, file_cap):
    """preexec hook for the command (POSIX): bounded CPU, file size, no core dumps, optional memory."""
    cpu = int(limits.timeout_sec * 2) + 5
    def apply():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_FSIZE, (file_cap, file_cap))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if limits.max_memory_bytes:
            resource.setrlimit(resource.RLIMIT_AS, (limits.max_memory_bytes, limits.max_memory_bytes))
    return apply


def _run_command(args, *, env, cwd, timeout=None, watch=None, file_cap=None):
    """Run a command without a shell and return its stdout (at most max_output_bytes). While it runs the
    cancel request, the wall-clock bound, the output size and `watch` (called about once a second; it may raise
    JobLimitExceeded) are checked. On any exit other than success the command and all descendants are terminated."""
    limits = _limits()
    timeout = limits.timeout_sec if timeout is None else timeout
    raise_if_cancelled()
    group = {'start_new_session': True} if os.name != 'nt' else {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    if os.name != 'nt':
        # Slack above the cap so a writer is seen exceeding it rather than silently truncated.
        group['preexec_fn'] = _rlimits(limits, (file_cap or limits.max_output_bytes) + 65536)
    deadline = time.monotonic() + timeout
    next_watch = 0.0
    with tempfile.TemporaryFile() as out:
        with subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL, **group) as proc:
            try:
                while True:
                    try:
                        proc.wait(timeout=_CANCEL_POLL_SEC)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    if time.monotonic() >= deadline:
                        raise JobLimitExceeded('timeout')
                    if os.fstat(out.fileno()).st_size > limits.max_output_bytes:
                        raise JobLimitExceeded('output_limit')
                    raise_if_cancelled()
                    if watch and time.monotonic() >= next_watch:
                        watch()
                        next_watch = time.monotonic() + 1.0
            except BaseException:
                _terminate_tree(proc)
                raise
        size = out.seek(0, os.SEEK_END)
        if size > limits.max_output_bytes:
            raise JobLimitExceeded('output_limit')
        out.seek(0)
        data = out.read()
    if proc.returncode and proc.returncode in (-getattr(signal, 'SIGXFSZ', 0), 128 + getattr(signal, 'SIGXFSZ', 0)):  # killed, or reported by a wrapping shell
        # The file-size rlimit stopped a writer faster than the polling saw it.
        raise JobLimitExceeded('size_limit' if file_cap else 'output_limit')
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, args, data)
    return data


def _discard_partial_clone(repo):
    """Remove a clone this job started and did not finish, so a retry starts clean."""
    def writable(func, path, _):
        os.chmod(path, stat.S_IWRITE)
        func(path)
    if repo.is_symlink() or not repo.exists():
        return
    try:
        shutil.rmtree(repo, onerror=writable)
    except OSError:
        pass  # best effort; the original failure is what the caller must see


def execute(root, project, step, remote, branch, allowed_hosts):
    url = urlsplit(remote)
    if url.scheme!='https' or url.hostname not in allowed_hosts or url.username or url.password or url.query or url.fragment or url.port not in (None,443):
        raise ValueError('remote not allowed')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,254}',branch) or '..' in branch:
        raise ValueError('invalid branch')
    root = Path(root).resolve(strict=True)
    repo = root / str(project)
    if repo.is_symlink() or repo.resolve().parent != root:
        raise ValueError('invalid workspace')
    env = {k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','LANG')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT='0',GIT_ALLOW_PROTOCOL='https',GIT_LFS_SKIP_SMUDGE='1')
    def git(*args, network=False, **kw):
        auth_env = getattr(_ctx, 'fetch_environment', None)
        command_env = {**env, **auth_env()} if network and auth_env else env
        return _run_command(['git','-c','http.followRedirects=false','-c','credential.helper=','-c','core.hooksPath='+os.devnull,*args],
                            env=command_env,cwd=root,**kw)
    def verify_origin():
        if git('-C',str(repo),'remote','get-url','origin').decode().strip()!=remote:
            raise ValueError('remote mismatch')

    branch_ref = 'refs/heads/' + branch
    if step == 2:
        cap = _limits().max_repo_bytes
        def watch():
            if _tree_size(repo, cap) > cap:
                raise JobLimitExceeded('size_limit')

        creating = not repo.exists()
        if not creating:
            verify_origin()
        try:
            if creating:
                git('clone', '--bare', '--single-branch', '--branch', branch, '--', remote, str(repo),
                    network=True, watch=watch, file_cap=cap)
                verify_origin()
            else:
                # A connection retry after invalidation must use the current approved branch tip.
                git('-C', str(repo), 'fetch', '--no-tags', '--', 'origin', '+' + branch_ref + ':' + branch_ref,
                    network=True, watch=watch, file_cap=cap)
            watch()
            commit = git('-C', str(repo), 'rev-parse', '--verify', branch_ref + '^{commit}').decode().strip()
            return {'commit': commit}
        except BaseException as exc:
            if creating or (isinstance(exc, JobLimitExceeded) and exc.code == 'size_limit'):
                _discard_partial_clone(repo)
            raise
    if step == 3:
        verify_origin()
        paths = git('-C', str(repo), 'ls-tree', '-rz', '--name-only', branch_ref)
        return discover(paths.decode(errors='replace').split('\0'))
    raise ValueError('unsupported step')


WORKER_LOCK = 1733795859  # one setup worker globally: a session-level advisory lock


def reconcile_interrupted(db):
    """Fail jobs left 'running' by a worker that died. Only the worker holding WORKER_LOCK may call this,
    so nothing it fails can still be executing. A job that had a cancel request ends as 'cancelled' and its
    step returns to pending, like any cancelled job; the rest end as 'interrupted' and their step fails.
    Returns the number of jobs failed."""
    db.execute("UPDATE project_setup_steps s SET state=CASE WHEN j.cancel_requested_at IS NULL THEN 'failed' ELSE 'pending' END FROM setup_jobs j WHERE j.state='running' AND s.project_id=j.project_id AND s.step=j.step AND s.revision=j.revision")
    return db.execute("UPDATE setup_jobs SET state='failed',finished_at=now(),evidence=CASE WHEN cancel_requested_at IS NULL THEN '{\"error\":\"interrupted\"}'::jsonb ELSE '{\"error\":\"cancelled\"}'::jsonb END WHERE state='running'").rowcount


def process_next(db, root, allowed_hosts, limits=None, keyring=None, installer=None, github_app=None):
    """Run the oldest queued job, if any. Returns (job id, final state) or None. The caller holds WORKER_LOCK
    and commits; the 'running' state is committed here so a crash is visible and reconciled on restart.

    Cancellation: while the job runs, the durable request (cancel_requested_at) is polled by the commands it
    starts. A request that arrives after the work finished still wins: the result is recorded as cancelled
    and never passes the step, so an accepted cancel is never followed by a pass."""
    from psycopg.types.json import Jsonb
    row = db.execute("""
        SELECT j.id,j.project_id,j.step,j.revision,p.git_remote,p.git_branch,e.profile,a.agent
        FROM setup_jobs j JOIN projects p ON p.id=j.project_id
        LEFT JOIN project_environment_profiles e ON e.project_id=j.project_id AND j.step=4
        LEFT JOIN portal_workflow_activation a ON a.project_id=j.project_id AND j.step=6
        WHERE j.state='queued' ORDER BY j.created_at LIMIT 1 FOR UPDATE OF j SKIP LOCKED
    """).fetchone()
    if not row:
        return None
    ident,project,step,revision,remote,branch,profile,agent=row
    db.execute("UPDATE setup_jobs SET state='running' WHERE id=%s",(ident,))
    db.commit()

    def requested():
        flag=db.execute('SELECT cancel_requested_at IS NOT NULL FROM setup_jobs WHERE id=%s',(ident,)).fetchone()[0]
        db.commit()  # keep no transaction open while a command runs
        return flag

    app_used = False

    def fetch_environment():
        from credential_vault import git_env, resolve

        nonlocal app_used
        auth = resolve(db, keyring, project, remote) if keyring is not None else None
        db.commit()
        if auth is None and step == 2 and github_app is not None:
            from github_app_git import GitHubGitError

            try:
                auth = github_app.resolve(remote)
            except GitHubGitError as exc:
                raise EnvironmentError(str(exc)) from None
            app_used = auth is not None
        return git_env(auth) if auth is not None else {}

    cancelled=False
    _ctx.check=requested
    _ctx.limits=limits
    _ctx.fetch_environment = fetch_environment if keyring is not None or github_app is not None else None
    try:
        if step == 4:
            if installer is None:
                raise EnvironmentError("environment_unconfigured")
            env = probe_env()

            def probe(args):
                return _run_command(args, env=env, cwd=installer.cache, timeout=min(5, _limits().timeout_sec))

            evidence = installer.apply(profile, probe, raise_if_cancelled, _limits().timeout_sec)
        elif step == 6:
            from portal_activation import ActivationError, verify_onboarding

            if urlsplit(remote).scheme != 'https' or urlsplit(remote).hostname not in allowed_hosts:
                raise EnvironmentError("remote_not_allowed")
            next_check = 0.0

            def cancelled_verification():
                nonlocal next_check
                now = time.monotonic()
                if now < next_check:
                    return False
                next_check = now + _CANCEL_POLL_SEC
                return requested()

            try:
                raise_if_cancelled()
                evidence = verify_onboarding(root, installer.cache if installer else None, project, remote,
                                             branch, agent, fetch_environment if keyring else lambda: {},
                                             cancelled_verification)
            except ActivationError as failure:
                code = str(failure)
                raise EnvironmentError(code if re.fullmatch(r"[a-z_]+", code) else "verification_failed") from None
        else:
            evidence=execute(root,project,step,remote,branch,allowed_hosts)
            if app_used:
                evidence["git_auth"] = "github_app"
        state='passed'
    except JobCancelled:
        evidence={'error':'cancelled'}
        state='failed'
        cancelled=True
    except JobLimitExceeded as exc:
        evidence={'error':exc.code}  # a fixed word only
        state='failed'
    except EnvironmentError as exc:
        evidence={'error':str(exc)}
        state='failed'
    except (OSError,ValueError,subprocess.SubprocessError):
        evidence={'error':'execution_failed'}
        state='failed'
    finally:
        _ctx.check=None
        _ctx.limits=None
        _ctx.fetch_environment = None
    # Lock order: project steps, then the job row (same as cancel, invalidate and enqueue).
    db.execute('SELECT step FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE',(project,)).fetchall()
    if db.execute('SELECT cancel_requested_at IS NOT NULL FROM setup_jobs WHERE id=%s FOR UPDATE',(ident,)).fetchone()[0] and not cancelled:
        evidence={'error':'cancelled'}
        state='failed'
        cancelled=True
    db.execute('UPDATE setup_jobs SET state=%s,evidence=%s,finished_at=now() WHERE id=%s',(state,Jsonb(evidence),ident))
    changed=db.execute("UPDATE project_setup_steps SET state=%s WHERE project_id=%s AND step=%s AND revision=%s AND state='running' RETURNING step",('pending' if cancelled else state,project,step,revision)).fetchone()
    if changed and state=='passed':
        db.execute("UPDATE project_setup_steps SET state='pending' WHERE project_id=%s AND step=%s AND state='locked'",(project,step+1))
    return ident,state


def run_one(dsn, root, allowed_hosts):
    """One-shot variant (tests and manual runs). The supervised service is setup_worker.py."""
    import psycopg
    with psycopg.connect(dsn) as db:
        # One worker globally; lock remains held during execution, released on crash.
        if not db.execute('SELECT pg_try_advisory_lock(%s)',(WORKER_LOCK,)).fetchone()[0]:
            return False
        reconcile_interrupted(db)
        return process_next(db,root,allowed_hosts) is not None


if __name__=='__main__':
    import setup_worker
    raise SystemExit(setup_worker.main())
