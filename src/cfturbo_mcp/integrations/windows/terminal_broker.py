"""File-spool bridge to a one-shot interactive Windows Terminal worker.

The installed CFturbo license accepts CFturbo only when a top-level
interactive PowerShell prompt starts it directly.  A visible Windows Terminal
created programmatically by the background MCP process (direct Popen,
ShellExecute, or Explorer shortcut) was still rejected with #3/-101.  The
supported on-demand mode is therefore:

1. MCP writes the typed request and waits for a worker.
2. When the user needs CFturbo, they open Windows Terminal and run the
   one-shot command reported by env_preflight / the submit tool.
3. That PowerShell directly starts CFturbo, returns its receipt, and exits
   (the terminal window closes).  No terminal is kept open while idle.

The spool is local files under ``<state_dir>/runtime/terminal``.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from cfturbo_mcp.integrations.windows.resource_lock import ExclusiveFileLock
from cfturbo_mcp.shared.errors import JobCancelled, TerminalRequestError, TerminalUnavailableError

PROTOCOL_VERSION = 1
ALLOWED_REQUESTS = ("cfturbo.batch_update", "cfturbo.export")
HEARTBEAT_STALE_AFTER_S = 5.0


def utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{secrets.token_hex(4)}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_project_terminal_script() -> Path | None:
    """Locate the packaged worker first, then the source/editable checkout."""
    try:
        from importlib.resources import files

        packaged = files("cfturbo_mcp").joinpath("resources", "terminal_worker.ps1")
        if packaged.is_file():
            return Path(str(packaged))
    except (ImportError, OSError, TypeError):
        pass
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "scripts" / "terminal_worker.ps1"
        if candidate.is_file():
            return candidate
    return None


class TerminalHealth(BaseModel):
    status: str
    fresh: bool = False
    state: str | None = None
    pid: int | None = None
    worker_id: str | None = None
    updated_at: str | None = None
    age_ms: int | None = None
    busy_request: str | None = None
    capabilities: list[str] = []
    detail: str | None = None
    manual_command: str | None = None
    persistent_command: str | None = None


class TerminalBroker:
    def __init__(
        self,
        state_dir: Path,
        *,
        terminal_script: Path | None = None,
        cfturbo_exe: Path | None = None,
    ) -> None:
        self.state_dir = state_dir.resolve()
        self.runtime_dir = self.state_dir / "runtime"
        self.root = self.runtime_dir / "terminal"
        self.requests_dir = self.root / "requests"
        self.responses_dir = self.root / "responses"
        self.worker_file = self.root / "worker.json"
        self.lock_file = self.runtime_dir / "locks" / "cfturbo-terminal.lock"
        # An explicitly supplied path is authoritative (including a missing
        # fixture path used to test manual mode diagnostics).
        self.terminal_script = terminal_script if terminal_script is not None else find_project_terminal_script()
        self.cfturbo_exe = cfturbo_exe.resolve() if cfturbo_exe else None
        for directory in (self.requests_dir, self.responses_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def _worker_command(self, *, persistent: bool) -> str | None:
        if self.terminal_script is None or not self.terminal_script.is_file():
            return None

        def quote(value: object) -> str:
            return "'" + str(value).replace("'", "''") + "'"

        parts = [
            "pwsh",
            "-NoProfile",
            "-File",
            quote(self.terminal_script),
            "-StateDir",
            quote(self.state_dir),
        ]
        if not persistent:
            parts += ["-Once", "-ExitHost"]
        if self.cfturbo_exe:
            parts += ["-CFTurboExe", quote(self.cfturbo_exe)]
        return " ".join(parts)

    def manual_command(self) -> str | None:
        """One-shot command the user runs in a visible Windows Terminal prompt."""
        return self._worker_command(persistent=False)

    def persistent_command(self) -> str | None:
        """Manually started command that keeps serving queued jobs until closed."""
        return self._worker_command(persistent=True)

    def health(self) -> TerminalHealth:
        raw = read_json(self.worker_file)
        if not isinstance(raw, dict):
            command = self.manual_command()
            if command:
                return TerminalHealth(
                    status="on_demand",
                    fresh=False,
                    capabilities=list(ALLOWED_REQUESTS),
                    detail=(
                        "No worker is running. Open Windows Terminal manually and run manual_command "
                        "for one job (the window closes afterwards), or persistent_command once to "
                        "serve queued jobs until you close the window."
                    ),
                    manual_command=command,
                    persistent_command=self.persistent_command(),
                )
            return TerminalHealth(
                status="missing",
                detail="CFturbo terminal worker heartbeat not found and worker script is unavailable",
                persistent_command=self.persistent_command(),
            )
        updated_raw = raw.get("updated_at")
        try:
            updated = datetime.fromisoformat(str(updated_raw))
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=UTC)
            age = max(0.0, (datetime.now(UTC) - updated).total_seconds())
            fresh = age <= HEARTBEAT_STALE_AFTER_S
        except (TypeError, ValueError):
            age = None
            fresh = False
        raw_state = raw.get("state")
        status = (
            ("ready" if raw_state == "idle" else "busy")
            if fresh and raw_state in {"idle", "busy"}
            else ("stale" if not fresh else "unknown")
        )
        return TerminalHealth(
            status=status,
            fresh=fresh,
            state=raw_state if isinstance(raw_state, str) else None,
            pid=raw.get("pid") if isinstance(raw.get("pid"), int) else None,
            worker_id=raw.get("worker_id") if isinstance(raw.get("worker_id"), str) else None,
            updated_at=updated_raw if isinstance(updated_raw, str) else None,
            age_ms=int(age * 1000) if age is not None else None,
            busy_request=raw.get("busy_request") if isinstance(raw.get("busy_request"), str) else None,
            capabilities=[x for x in raw.get("capabilities", []) if isinstance(x, str)]
            if isinstance(raw.get("capabilities"), list)
            else [],
            detail=None if fresh else "CFturbo terminal worker heartbeat is stale",
            manual_command=self.manual_command(),
            persistent_command=self.persistent_command(),
        )

    @contextmanager
    def _one_cfturbo_at_a_time(
        self,
        wait_timeout_s: float,
        should_cancel: Any = None,
    ) -> Iterator[None]:
        lock = ExclusiveFileLock(self.lock_file)
        lock.acquire(wait_timeout_s=wait_timeout_s, should_cancel=should_cancel)
        try:
            yield
        finally:
            lock.release()

    @staticmethod
    def _signal_cancel(request: dict[str, Any]) -> None:
        try:
            working_dir = Path(str(request.get("payload", {}).get("working_dir", "")))
            cancel_name = str(request.get("payload", {}).get("cancel_file", ""))
            if working_dir.is_dir() and cancel_name and Path(cancel_name).name == cancel_name:
                (working_dir / cancel_name).write_text("cancel\n", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _clear_cancel(request: dict[str, Any]) -> None:
        try:
            working_dir = Path(str(request.get("payload", {}).get("working_dir", "")))
            cancel_name = str(request.get("payload", {}).get("cancel_file", ""))
            if cancel_name and Path(cancel_name).name == cancel_name:
                (working_dir / cancel_name).unlink(missing_ok=True)
        except OSError:
            pass

    def execute(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        timeout_s: float,
        should_cancel: Any = None,
    ) -> dict[str, Any]:
        """Enqueue one whitelisted command and wait for its one-shot worker.

        A receipt describes a returned process, not business success. Callers
        must validate CFturbo logs and artifacts. If no worker is running, the
        request waits for a user to start the one-shot command; it never opens
        a terminal by itself (programmatic Windows Terminal launches were not
        accepted by the installed CFturbo license).
        """
        if kind not in ALLOWED_REQUESTS:
            raise TerminalRequestError(f"request kind is not allowed: {kind}")
        with self._one_cfturbo_at_a_time(float("inf"), should_cancel=should_cancel):
            request_id = f"req_{time.time_ns()}_{secrets.token_hex(4)}"
            request = {
                "schema_version": PROTOCOL_VERSION,
                "request_id": request_id,
                "kind": kind,
                "created_at": utc_iso(),
                "payload": {
                    **payload,
                    "timeout_s": float(timeout_s),
                    "cancel_file": f"{request_id}.cancel",
                },
            }
            request_path = self.requests_dir / f"{request_id}.json"
            response_path = self.responses_dir / f"{request_id}.json"
            write_json_atomic(request_path, request)
            health = self.health()
            worker_seen = health.status in {"ready", "busy"}
            if not worker_seen and health.manual_command is None:
                request_path.unlink(missing_ok=True)
                raise TerminalUnavailableError(
                    "CFturbo terminal worker script is unavailable and no live worker was found"
                )
            # A person can start the on-demand terminal after the MCP call has
            # returned its job_id. The grace period is separate from CFturbo's
            # own timeout; after a worker appears the process deadline resets.
            human_grace = max(30.0, min(timeout_s, 120.0))
            wait_worker_until = time.monotonic() + human_grace
            deadline = time.monotonic() + timeout_s + 20.0
            last_cancel_check = 0.0
            cancel_sent = False
            cancel_deadline: float | None = None
            settled = False
            last_liveness_check = time.monotonic()
            try:
                while True:
                    response = read_json(response_path)
                    if isinstance(response, dict):
                        settled = True
                        self._clear_cancel(request)
                        if (
                            response.get("schema_version") != PROTOCOL_VERSION
                            or response.get("request_id") != request_id
                        ):
                            raise TerminalRequestError("terminal worker returned a mismatched receipt")
                        if response.get("status") in {"error", "expired"}:
                            raise TerminalRequestError(
                                str(response.get("error") or "terminal worker rejected the request")
                            )
                        if response.get("status") == "cancelled":
                            raise JobCancelled(str(response.get("error") or "CFturbo job was cancelled"))
                        return response
                    now = time.monotonic()
                    if should_cancel is not None and not cancel_sent and now - last_cancel_check >= 0.2:
                        last_cancel_check = now
                        if should_cancel():
                            cancel_sent = True
                            self._signal_cancel(request)
                            try:
                                request_path.unlink()
                                removed = True
                            except FileNotFoundError:
                                removed = False
                            if removed:
                                settled = True
                                raise JobCancelled("CFturbo job cancelled before the worker claimed the request")
                            # A worker already claimed the request; wait for its
                            # explicit cancelled receipt so we know the process
                            # has stopped before reporting a terminal state.
                            worker_seen = True
                            cancel_deadline = now + 30.0
                    if cancel_deadline is not None and now >= cancel_deadline:
                        raise TerminalRequestError(
                            "cancellation was requested but the CFturbo worker did not confirm process exit"
                        )
                    if worker_seen and now - last_liveness_check >= 0.5:
                        last_liveness_check = now
                        current = self.health()
                        if current.status not in {"ready", "busy"}:
                            # The worker that was going to serve us disappeared
                            # or went stale. Keep the request pending and ask
                            # the user to start a replacement worker.
                            worker_seen = False
                            wait_worker_until = now + human_grace
                    if not worker_seen:
                        current = self.health()
                        if current.status in {"ready", "busy"}:
                            worker_seen = True
                            last_liveness_check = time.monotonic()
                            deadline = time.monotonic() + timeout_s + 20.0
                        elif now >= wait_worker_until:
                            cancel_sent = True
                            self._signal_cancel(request)
                            request_path.unlink(missing_ok=True)
                            command = self.manual_command()
                            raise TerminalUnavailableError(
                                "No on-demand CFturbo terminal worker was started within "
                                f"{int(human_grace)} seconds. Open Windows Terminal and run: "
                                f"{command or 'terminal_worker.ps1'}"
                            )
                    elif time.monotonic() >= deadline:
                        cancel_sent = True
                        self._signal_cancel(request)
                        request_path.unlink(missing_ok=True)
                        raise TerminalRequestError(
                            f"timed out waiting for CFturbo terminal worker receipt ({timeout_s}s)"
                        )
                    time.sleep(0.05)
            finally:
                if not settled and not cancel_sent:
                    # Unexpected DB/I/O errors must not leave a request for a
                    # later one-shot worker to execute behind this job's back.
                    self._signal_cancel(request)
                    request_path.unlink(missing_ok=True)
