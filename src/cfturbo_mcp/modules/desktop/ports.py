"""Desktop capture contract."""

from __future__ import annotations

from typing import Any, Protocol


class DesktopCapturePort(Protocol):
    def list_visible_windows(self) -> list[dict[str, Any]]: ...

    def capture_window_png(self, hwnd: int) -> dict[str, Any]: ...
