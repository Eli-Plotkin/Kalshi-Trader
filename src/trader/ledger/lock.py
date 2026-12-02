"""Single-instance guard: one bot (or restore) per database file."""
from __future__ import annotations

import os


# --- single-instance guard ---

class InstanceLockError(RuntimeError):
    """Another process already holds the lock for this database."""


class InstanceLock:
    """Exclusive advisory lock (flock) on `<db path>.lock`.

    Two bots must never run against the same database. The OS drops the lock if
    the process dies, so a crash never leaves a stale lock behind. Not reentrant:
    a second InstanceLock on the same path fails even within one process.
    """

    def __init__(self, db_path):
        self.path = f"{db_path}.lock"
        self._fd = None

    def acquire(self):
        import fcntl
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = ""
            try:
                holder = os.pread(fd, 64, 0).decode(errors="replace").strip()
            except OSError:
                pass
            os.close(fd)
            raise InstanceLockError(
                f"Another bot instance already holds {self.path}"
                + (f" (pid {holder})" if holder else "") + ".")
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        self._fd = fd
        return self

    def release(self):
        if self._fd is None:
            return
        import fcntl
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
