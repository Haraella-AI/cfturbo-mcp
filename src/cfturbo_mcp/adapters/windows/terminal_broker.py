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
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from pydantic import BaseModel

from cfturbo_mcp.domain.errors import TerminalRequestError, TerminalUnavailableError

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
    """Locate scripts/terminal_worker.ps1 in this source/editable installation."""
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


class TerminalBroker:
    def __init__(
        self, state_dir: Path, *, terminal_script: Path | None = None,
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

    def manual_command(self) -> str | None:
        """One-shot command the user runs in a visible Windows Terminal prompt."""
        if self.terminal_script is None or not self.terminal_script.is_file():
            return None

        def quote(value: object) -> str:
            return "'" + str(value).replace("'", "''") + "'"

        parts = [
            "&", quote(self.terminal_script), "-StateDir", quote(self.state_dir),
            "-Once", "-ExitHost",
        ]
        if self.cfturbo_exe:
            parts += ["-CFTurboExe", quote(self.cfturbo_exe)]
        return " ".join(parts)

    def health(self) -> TerminalHealth:
        raw = read_json(self.worker_file)
        if not isinstance(raw, dict):
            command = self.manual_command()
            if command:
                return TerminalHealth(
                    status="on_demand", fresh=False, capabilities=list(ALLOWED_REQUESTS),
                    detail="No worker is running. Open Windows Terminal only when a CFturbo job needs it, run manual_command, and the window closes after the job.",
                    manual_command=command,
                )
            return TerminalHealth(status="missing", detail="CFturbo terminal worker heartbeat not found and worker script is unavailable")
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
        status = ("ready" if raw_state == "idle" else "busy") if fresh and raw_state in {"idle", "busy"} else ("stale" if not fresh else "unknown")
        return TerminalHealth(
            status=status,
            fresh=fresh,
            state=raw_state if isinstance(raw_state, str) else None,
            pid=raw.get("pid") if isinstance(raw.get("pid"), int) else None,
            worker_id=raw.get("worker_id") if isinstance(raw.get("worker_id"), str) else None,
            updated_at=updated_raw if isinstance(updated_raw, str) else None,
            age_ms=int(age * 1000) if age is not None else None,
            busy_request=raw.get("busy_request") if isinstance(raw.get("busy_request"), str) else None,
            capabilities=[x for x in raw.get("capabilities", []) if isinstance(x, str)] if isinstance(raw.get("capabilities"), list) else [],
            detail=None if fresh else "CFturbo terminal worker heartbeat is stale",
            manual_command=self.manual_command(),
        )

    @contextmanager
    def _one_cfturbo_at_a_time(self, wait_timeout_s: float) -> Iterator[None]:
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + wait_timeout_s
        while True:
            try:
                descriptor = os.open(self.lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(descriptor, "w", encoding="ascii") as handle:
                    handle.write(f"{os.getpid()}\n{utc_iso()}\n")
                break
            except FileExistsError:
                try:
                    if time.time() - self.lock_file.stat().st_mtime > 900:
                        self.lock_file.unlink(missing_ok=True)
                        continue
                except OSError:
                    continue
                if time.monotonic() >= deadline:
                    raise TerminalRequestError("timed out waiting for another CFturbo terminal job to finish")
                time.sleep(0.1)
        try:
            yield
        finally:
            self.lock_file.unlink(missing_ok=True)

    def execute(self, kind: str, payload: dict[str, Any], *, timeout_s: float) -> dict[str, Any]:
        """Enqueue one whitelisted command and wait for its one-shot worker.

        A receipt describes a returned process, not business success. Callers
        must validate CFturbo logs and artifacts. If no worker is running, the
        request waits for a user to start the one-shot command; it never opens
        a terminal by itself (programmatic Windows Terminal launches were not
        accepted by the installed CFturbo license).
        """
        if kind not in ALLOWED_REQUESTS:
            raise TerminalRequestError(f"request kind is not allowed: {kind}")
        with self._one_cfturbo_at_a_time(timeout_s + 20):
            request_id = f"req_{time.time_ns()}_{secrets.token_hex(4)}"
            request = {
                "schema_version": PROTOCOL_VERSION,
                "request_id": request_id,
                "kind": kind,
                "created_at": utc_iso(),
                "payload": {**payload, "timeout_s": float(timeout_s)},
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
            while True:
                response = read_json(response_path)
                if isinstance(response, dict):
                    if response.get("schema_version") != PROTOCOL_VERSION or response.get("request_id") != request_id:
                        raise TerminalRequestError("terminal worker returned a mismatched receipt")
                    if response.get("status") == "error":
                        raise TerminalRequestError(str(response.get("error") or "terminal worker rejected the request"))
                    return response
                if not worker_seen:
                    current = self.health()
                    if current.status in {"ready", "busy"}:
                        worker_seen = True
                        deadline = time.monotonic() + timeout_s + 20.0
                    elif time.monotonic() >= wait_worker_until:
                        request_path.unlink(missing_ok=True)
                        command = self.manual_command()
                        raise TerminalUnavailableError(
                            "No on-demand CFturbo terminal worker was started within "
                            f"{int(human_grace)} seconds. Open Windows Terminal and run: {command or 'terminal_worker.ps1'}"
                        )
                elif time.monotonic() >= deadline:
                    request_path.unlink(missing_ok=True)
                    raise TerminalRequestError(f"timed out waiting for CFturbo terminal worker receipt ({timeout_s}s)")
                time.sleep(0.05)
