"""Serialize refresh-token rotation across CLI and hook processes."""
from contextlib import contextmanager
import os
import time


def _lock(handle):
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle):
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _current(handle, path):
    """True while the held lock is still the file at ``path``.

    A holder with ``discard=True`` unlinks the lock file before releasing it, so a
    waiter can acquire an orphaned inode; it must then retry on the new file.
    """
    try:
        held, named = os.fstat(handle.fileno()), os.stat(path)
    except FileNotFoundError:
        return False
    return (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino)


@contextmanager
def credential_lock(config_path, timeout=12, discard=False):
    """Hold ``<config>.refresh.lock``; ``discard`` deletes it before release."""
    path = config_path.with_suffix(".refresh.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    while True:
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        handle = os.fdopen(fd, "r+b")
        try:
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"0")
                handle.flush()
            while True:
                try:
                    _lock(handle)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Credential refresh already in progress")
                    time.sleep(0.05)
            if _current(handle, path):
                break
            _unlock(handle)
        except BaseException:
            handle.close()
            raise
        handle.close()
    try:
        yield
    finally:
        try:
            if discard and os.name != "nt":
                path.unlink(missing_ok=True)  # still held: a waiter sees the inode change and retries
            _unlock(handle)
        finally:
            handle.close()
            if discard and os.name == "nt":
                # Windows can't delete an open file, so delete after closing. If a
                # waiter already has it open the delete fails and the file stays:
                # harmless, the next discarding holder removes it.
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
