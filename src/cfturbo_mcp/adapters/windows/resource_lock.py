"""Cross-process exclusive file lock released automatically by the OS.

The lock is intentionally byte-range/OS-lock based instead of an mtime-based
lease: a crashed process cannot leave the resource locked, and a long-running
job cannot lose its lock merely because its timeout exceeds a fixed TTL.
"""

from __future__ import annotations

import errno
import os
import time
from collections.abc import Callable
from pathlib import Path

from cfturbo_mcp.domain.errors import JobCancelled


class LockTimeoutError(TimeoutError):
    pass


class ExclusiveFileLock:
    def __init__(self, path: Path, *, poll_interval_s: float = 0.1) -> None:
        self.path = Path(path)
        self.poll_interval_s = poll_interval_s
        self._fd: int | None = None

    def _try_lock(self, fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]
            return True
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                return False
            raise

    def acquire(
        self,
        *,
        wait_timeout_s: float | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_wait: Callable[[float], None] | None = None,
    ) -> ExclusiveFileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            started = time.monotonic()
            deadline = started + wait_timeout_s if wait_timeout_s is not None else None
            while True:
                if should_cancel is not None and should_cancel():
                    raise JobCancelled("job cancellation requested while waiting for a resource lock")
                if self._try_lock(fd):
                    self._fd = fd
                    owner = f"{os.getpid()} {time.time_ns()}\n".encode("ascii").ljust(128, b" ")
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, owner)
                    return self
                if deadline is not None and time.monotonic() >= deadline:
                    raise LockTimeoutError(f"timed out waiting for resource lock: {self.path}")
                if on_wait is not None:
                    on_wait(time.monotonic() - started)
                time.sleep(self.poll_interval_s)
        except BaseException:
            if self._fd is not None:
                self.release()
            else:
                os.close(fd)
            raise

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)  # type: ignore[attr-defined]
        finally:
            os.close(fd)

    def __enter__(self) -> ExclusiveFileLock:
        return self.acquire()

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()
