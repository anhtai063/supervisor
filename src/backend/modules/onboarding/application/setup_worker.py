"""Lifetime of a setup worker and its database session."""
import logging
import threading

log = logging.getLogger("setup_worker")


class WorkerAlreadyRunning(RuntimeError):
    pass


class WorkerLost(RuntimeError):
    """The database connection, and with it the worker lock, can no longer be trusted."""


class SetupWorker:
    def __init__(self, *, connect, database_error, try_lock, reconcile, process_next, poll_interval):
        self._connect = connect
        self._database_error = database_error
        self._try_lock = try_lock
        self._reconcile = reconcile
        self._process_next = process_next
        self._poll = poll_interval
        self._stop = threading.Event()
        self._db = None

    @property
    def stopping(self):
        return self._stop.is_set()

    def request_stop(self):
        self._stop.set()

    def start(self):
        """Take the worker lock and reconcile interrupted jobs. Returns how many jobs were failed."""
        db = self._connect()
        try:
            if not self._try_lock(db):
                raise WorkerAlreadyRunning()
            interrupted = self._reconcile(db)
            db.commit()
        except BaseException:
            db.close()
            raise
        self._db = db
        return interrupted

    def run(self):
        """Process queued jobs until a stop is requested; returns the number processed."""
        processed = 0
        while not self._stop.is_set():
            try:
                result = self._process_next(self._db)
                self._db.commit()
            except self._database_error:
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
