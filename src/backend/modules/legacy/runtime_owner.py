"""One live Supervisor service per authority directory during reconciliation."""

import os
from contextlib import contextmanager
from pathlib import Path

from modules.legacy.storage import StorageError


@contextmanager
def runtime_owner(root: Path):
    # Closing this non-inheritable descriptor releases the lock, including
    # after process exit. The lock file itself must stay in place.
    with (root / ".supervisor-runtime.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise StorageError("Supervisor runtime already owns this authority") from None
        yield
