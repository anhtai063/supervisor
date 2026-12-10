"""Supervised setup worker (MP-30-01): one long-lived process, no listener.

Run it under a service manager (see deploy/supervisor-setup-worker.service). It
- takes the global worker lock for its whole life, so a second worker exits instead of competing;
- on start fails jobs a dead predecessor left 'running' (reconciliation), without re-executing them;
- stops gracefully on SIGTERM/SIGINT: the job in progress is finished, no new job is taken; a second
  signal exits at once and leaves that job for the next start to reconcile;
- treats any database error as fatal (exit 1) so the supervisor restarts it and the lock is re-taken.

Exit codes: 0 clean stop, 1 database loss or error, 2 configuration, 75 another worker is running.
No secret, remote URL or exception text is logged; job ids and states only.
"""
import json
import logging
import os
import signal
import sys
import threading
from pathlib import Path

import setup_jobs

EXIT_CONFIG = 2
EXIT_ALREADY_RUNNING = 75
log = logging.getLogger("setup_worker")


class WorkerAlreadyRunning(RuntimeError):
    pass


class WorkerLost(RuntimeError):
    """The database connection, and with it the worker lock, can no longer be trusted."""


class SetupWorker:
    def __init__(self, dsn, root, allowed_hosts, poll_interval=2.0, limits=None, keyring=None, installer=None, github_app=None):
        self._dsn, self._root, self._hosts, self._poll = dsn, root, set(allowed_hosts), poll_interval
        self._limits = limits or setup_jobs.JobLimits()
        self._keyring = keyring
        self._installer = installer
        self._github_app = github_app
        self._stop = threading.Event()
        self._db = None

    @property
    def stopping(self):
        return self._stop.is_set()

    def request_stop(self):
        self._stop.set()

    def start(self):
        """Take the worker lock and reconcile interrupted jobs. Returns how many jobs were failed."""
        import psycopg

        db = psycopg.connect(self._dsn)
        try:
            if not db.execute("SELECT pg_try_advisory_lock(%s)", (setup_jobs.WORKER_LOCK,)).fetchone()[0]:
                raise WorkerAlreadyRunning()
            interrupted = setup_jobs.reconcile_interrupted(db)
            db.commit()
        except BaseException:
            db.close()
            raise
        self._db = db
        return interrupted

    def run(self):
        """Process queued jobs until a stop is requested; returns the number processed."""
        import psycopg

        processed = 0
        while not self._stop.is_set():
            try:
                result = setup_jobs.process_next(self._db, self._root, self._hosts, self._limits,
                                                 self._keyring, self._installer, self._github_app)
                self._db.commit()
            except psycopg.Error:
                raise WorkerLost() from None
            if result:
                processed += 1
                log.info("job %s finished: %s", *result)
                continue
            self._stop.wait(self._poll)
        return processed

    def close(self):
        """Closing the connection releases the worker lock."""
        if self._db is not None:
            try:
                self._db.close()
            finally:
                self._db = None


def install_signal_handlers(worker):
    """First SIGTERM/SIGINT: finish the current job and stop. Second: exit immediately. Returns the old handlers."""
    def handler(signum, frame):
        if worker.stopping:
            raise SystemExit(1)
        log.info("stop requested; finishing the current job")
        worker.request_stop()
    previous = {}
    for name in ("SIGTERM", "SIGINT"):
        number = getattr(signal, name, None)
        if number is not None:
            previous[number] = signal.signal(number, handler)
    return previous


def poll_interval(env):
    try:
        return min(60.0, max(0.5, float(env.get("SUPERVISOR_SETUP_POLL_SEC", "2"))))
    except ValueError:
        return 2.0


def main(env=None):
    env = os.environ if env is None else env
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    missing = [k for k in ("SUPERVISOR_POSTGRES_DSN", "SUPERVISOR_SETUP_ROOT", "SUPERVISOR_SETUP_GIT_HOSTS") if not env.get(k, "").strip()]
    if missing:
        log.error("missing configuration: %s", ", ".join(missing))
        return EXIT_CONFIG
    hosts = {h.strip().lower() for h in env["SUPERVISOR_SETUP_GIT_HOSTS"].split(",") if h.strip()}
    if not hosts:
        log.error("SUPERVISOR_SETUP_GIT_HOSTS lists no host")
        return EXIT_CONFIG
    try:
        limits = setup_jobs.JobLimits.from_env(env)
    except ValueError as exc:
        log.error("invalid setting %s", exc)  # the name only, never the value
        return EXIT_CONFIG
    import psycopg

    keyring = None
    if env.get("SUPERVISOR_VAULT_KEYS", "").strip():
        from credential_vault import Keyring, VaultError

        try:
            keyring = Keyring.from_env(env["SUPERVISOR_VAULT_KEYS"])
        except VaultError:
            log.error("invalid setup worker vault key ring")
            return EXIT_CONFIG
    github_app = None
    github_app_file = env.get("SUPERVISOR_SETUP_GITHUB_APP_FILE", "")
    if github_app_file:
        from github_app_git import GitHubAppGit

        try:
            github_app = GitHubAppGit(json.loads(Path(github_app_file).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError):
            log.error("invalid setup worker GitHub App configuration")
            return EXIT_CONFIG
    installer = None
    filename = env.get("SUPERVISOR_ENVIRONMENT_CATALOG", "")
    cache = env.get("SUPERVISOR_TOOL_CACHE", "")
    if filename or cache:
        from environment_catalog import Catalog, EnvironmentInstaller

        try:
            if not filename or not cache:
                raise ValueError("incomplete environment settings")
            installer = EnvironmentInstaller(Catalog.load(filename), cache)
        except (OSError, ValueError, TypeError, KeyError):
            log.error("invalid setup worker environment catalog or cache")
            return EXIT_CONFIG
    worker = SetupWorker(env["SUPERVISOR_POSTGRES_DSN"], env["SUPERVISOR_SETUP_ROOT"], hosts,
                         poll_interval(env), limits, keyring, installer, github_app)
    install_signal_handlers(worker)
    try:
        interrupted = worker.start()
    except WorkerAlreadyRunning:
        log.error("another setup worker is running")
        return EXIT_ALREADY_RUNNING
    except psycopg.Error:
        log.error("database unavailable")
        return 1
    log.info("setup worker started; %d interrupted job(s) reconciled", interrupted)
    try:
        worker.run()
        log.info("setup worker stopped")
        return 0
    except WorkerLost:
        log.error("database connection lost; exiting so the supervisor can restart the worker")
        return 1
    finally:
        worker.close()


if __name__ == "__main__":
    raise SystemExit(main())
