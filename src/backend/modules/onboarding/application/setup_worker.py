"""Lifetime of a setup worker and its database session."""
import logging
import threading

from modules.onboarding.infrastructure import setup_jobs

log = logging.getLogger("setup_worker")


class WorkerAlreadyRunning(RuntimeError):
    pass


class WorkerLost(RuntimeError):
    """The database connection, and with it the worker lock, can no longer be trusted."""


class SetupWorker:
    def __init__(self, dsn, root, allowed_hosts, poll_interval=2.0, limits=None, keyring=None, installer=None):
        self._dsn, self._root, self._hosts, self._poll = dsn, root, set(allowed_hosts), poll_interval
        self._limits = limits or setup_jobs.JobLimits()
        self._keyring = keyring
        self._installer = installer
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
            if not setup_jobs.try_worker_lock(db):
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
                                                 self._keyring, self._installer)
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
