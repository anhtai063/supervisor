"""Process signal handling for the supervised setup worker."""
import logging
import signal

log = logging.getLogger("setup_worker")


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
