"""Desktop and interaction-context contracts."""

from __future__ import annotations

from typing import Any, Protocol


class TerminalHealthView(Protocol):
    status: str
    pid: int | None
    worker_id: str | None
    detail: str | None
    manual_command: str | None

    def model_dump(self, *, mode: str = "python") -> dict[str, Any]: ...


class TerminalPort(Protocol):
    def health(self) -> TerminalHealthView: ...

    def execute(
        self, kind: str, payload: dict[str, Any], *, timeout_s: float, should_cancel: Any = None
    ) -> dict[str, Any]: ...

    def manual_command(self) -> str | None: ...


class DesktopCapturePort(Protocol):
    def list_visible_windows(self) -> list[dict[str, Any]]: ...

    def capture_window_png(self, hwnd: int) -> dict[str, Any]: ...
