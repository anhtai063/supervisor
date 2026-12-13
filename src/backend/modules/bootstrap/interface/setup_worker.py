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
import logging
import os
import shutil
import sys
from functools import partial

from modules.bootstrap.infrastructure.vault_config import load_vault_keys
from modules.onboarding.application.setup_worker import SetupWorker, WorkerAlreadyRunning, WorkerLost
from modules.onboarding.infrastructure import setup_jobs
from modules.onboarding.interface.setup_worker import install_signal_handlers

EXIT_CONFIG = 2
EXIT_ALREADY_RUNNING = 75
log = logging.getLogger("setup_worker")


def poll_interval(env):
    try:
        return min(60.0, max(0.5, float(env.get("SUPERVISOR_SETUP_POLL_SEC", "2"))))
    except ValueError:
        return 2.0


def run_one(dsn, root, allowed_hosts):
    """Run one setup job with the worker's production dependencies."""
    from modules.bootstrap.infrastructure.portal_verifier import portal_verifier

    return setup_jobs.run_one(
        dsn, root, allowed_hosts, verifier_factory=portal_verifier, process_env=os.environ,
    )


def build_worker(dsn, root, allowed_hosts, poll_interval=2.0, limits=None, keyring=None, installer=None):
    import psycopg
    from modules.bootstrap.infrastructure.portal_verifier import portal_verifier

    return SetupWorker(
        connect=partial(psycopg.connect, dsn),
        database_error=psycopg.Error,
        try_lock=setup_jobs.try_worker_lock,
        reconcile=setup_jobs.reconcile_interrupted,
        process_next=partial(
            setup_jobs.process_next, root=root, allowed_hosts=set(allowed_hosts),
            limits=limits or setup_jobs.JobLimits(), keyring=keyring, installer=installer,
            verifier_factory=portal_verifier, process_env=os.environ,
        ),
        poll_interval=poll_interval,
    )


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
        from modules.access.infrastructure.credential_vault import VaultError

        try:
            keyring = load_vault_keys(env)
        except VaultError:
            log.error("invalid setup worker vault key ring")
            return EXIT_CONFIG
    installer = None
    filename = env.get("SUPERVISOR_ENVIRONMENT_CATALOG", "")
    cache = env.get("SUPERVISOR_TOOL_CACHE", "")
    if filename or cache:
        from modules.onboarding.infrastructure.environment_catalog import Catalog, EnvironmentInstaller

        try:
            if not filename or not cache:
                raise ValueError("incomplete environment settings")
            installer = EnvironmentInstaller(Catalog.load(filename), cache, which=shutil.which)
        except (OSError, ValueError, TypeError, KeyError):
            log.error("invalid setup worker environment catalog or cache")
            return EXIT_CONFIG
    worker = build_worker(env["SUPERVISOR_POSTGRES_DSN"], env["SUPERVISOR_SETUP_ROOT"], hosts,
                          poll_interval(env), limits, keyring, installer)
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
