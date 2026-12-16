"""Small process-lifetime helpers shared by workers and adapters.

The helpers deliberately fail safe:

* process identity includes the OS creation timestamp so a recycled PID does
  not make a dead worker look alive;
* permission errors while checking liveness are treated as "still alive" so a
  reaper never terminates a healthy job just because it could not inspect it.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any


def process_start_time(pid: int) -> float | None:
    """Return a stable creation timestamp for *pid*, or ``None`` if unreadable."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            import win32api
            import win32process

            handle = win32api.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            try:
                times = win32process.GetProcessTimes(handle)
                raw = times["CreationTime"] if isinstance(times, dict) else times[0]
                # ``GetProcessTimes`` returns pywintypes.datetime (a datetime
                # subclass) in current pywin32 versions. Calling float() on it
                # raises TypeError, which previously turned every Windows
                # process identity into None and disabled PID-reuse checks.
                if isinstance(raw, datetime):
                    return float(raw.timestamp())
                return float(raw)
            finally:
                win32api.CloseHandle(handle)
        except Exception:
            return None
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        raw = stat_path.read_text(encoding="ascii", errors="replace")
        fields = raw[raw.rfind(")") + 2 :].split()
        return float(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def process_is_alive(pid: int | None, expected_start: float | None = None) -> bool:
    """Return whether *pid* is alive and, when known, has the expected identity.

    An unreadable process is assumed alive. This favours keeping a possibly
    live long-running job over falsely declaring it abandoned.
    """
    if pid is None or pid <= 0:
        return False
    actual_start = process_start_time(pid)
    if actual_start is None:
        if os.name == "nt":
            try:
                import win32api

                handle = win32api.OpenProcess(0x1000, False, pid)
                win32api.CloseHandle(handle)
            except Exception as exc:
                # ERROR_ACCESS_DENIED means the process exists but cannot be
                # inspected; assume it is alive and re-check on the next poll.
                return getattr(exc, "winerror", None) == 5
            return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    if expected_start is not None and actual_start != expected_start:
        return False
    return True


class KillOnCloseJob:
    """Windows Job Object that terminates its assigned process when closed.

    The worker keeps this handle open for the lifetime of the child. If the
    worker crashes or is killed, Windows closes the handle and also terminates
    the solver/GUI process tree, so an OS resource lock cannot be released
    while an orphan child keeps modifying the same resources.
    """

    def __init__(self) -> None:
        self._job: Any = None

    def assign(self, process: Any) -> bool:
        if os.name != "nt":
            return True
        handle = getattr(process, "_handle", None)
        if handle is None:
            # Lightweight test doubles do not have a real OS process handle.
            return True
        try:
            import win32api
            import win32con
            import win32job

            job = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(
                job,
                win32job.JobObjectExtendedLimitInformation,
            )
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(
                job,
                win32job.JobObjectExtendedLimitInformation,
                info,
            )
            # AssignProcessToJobObject only requires these two rights. Asking
            # for PROCESS_ALL_ACCESS is denied for some child processes in
            # restricted/sandboxed sessions.
            child = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process.pid)
            try:
                win32job.AssignProcessToJobObject(job, child)
            finally:
                win32api.CloseHandle(child)
            self._job = job
            return True
        except Exception:
            self.close()
            return False

    def close(self) -> None:
        job, self._job = self._job, None
        if job is not None:
            try:
                import win32api

                win32api.CloseHandle(job)
            except Exception:
                pass

    def __enter__(self) -> KillOnCloseJob:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


def terminate_process_tree(pid: int) -> bool:
    """Best-effort force termination of a recorded process tree."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import subprocess

        try:
            completed = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
            return completed.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    import signal

    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False
