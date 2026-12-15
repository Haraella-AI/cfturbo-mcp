"""Desktop and interaction-context contracts."""

from __future__ import annotations

from typing import Any, Protocol


class TerminalPort(Protocol):
    def health(self) -> dict[str, Any]: ...

    def execute(self, kind: str, payload: dict[str, Any], *, timeout_s: float,
                should_cancel: Any = None) -> dict[str, Any]: ...
