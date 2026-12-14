"""The pipelines of a product run at the same time, each one in the worktree of its requirement. Two locks keep
them apart:
- the lock of a requirement, held while a pipeline runs on it: one pipeline at a time for each requirement;
- the lock of the main checkout, held while one is used, or master moved: by the consistency checks, which
  must see the requirements checked before them, and by the merges."""

import sys
import time
from contextlib import contextmanager

from .console import info
from .settings import LOCK_DIR


def try_lock(lock) -> bool:
    """An exclusive lock on the file, released when it is closed, also when the process is killed."""
    if sys.platform == "win32":
        import msvcrt
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextmanager
def file_lock(name: str, waiting: str, wait: bool = True):
    """Gives whether it has the lock: always, if it waits. Not reentrant, also in one process."""
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    with (LOCK_DIR / f"{name}.lock").open("a") as lock:
        if not try_lock(lock):
            if not wait:
                yield False
                return
            info(waiting)
            while not try_lock(lock):
                time.sleep(1)
        yield True


def requirement_lock(rid: str, wait: bool = True):
    return file_lock(rid, f"Another pipeline runs on {rid}: waiting for it to end...", wait)


def main_lock():
    return file_lock("main", "Another pipeline checks a requirement or merges: waiting for it...")
