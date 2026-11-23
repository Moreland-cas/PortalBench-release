"""Process-owned advisory locks on stable files; never unlink a lock file."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path


@contextmanager
def file_lock(path: str | Path, *, blocking: bool = False):
    """Yield whether the lock was acquired, and release it on every exit path.

    Keep the inode in place: unlinking a locked file allows another process
    to lock a different inode at the same path. The OS releases the lock if
    the owner crashes. File descriptors are not inherited by spawn workers.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
            try:
                msvcrt.locking(stream.fileno(), mode, 1)
                acquired = True
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
        else:
            import fcntl
            flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
            try:
                fcntl.flock(stream.fileno(), flags)
                acquired = True
            except BlockingIOError:
                pass
        yield acquired
    finally:
        try:
            if acquired and os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            stream.close()
