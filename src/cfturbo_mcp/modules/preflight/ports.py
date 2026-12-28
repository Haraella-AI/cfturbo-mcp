"""Preflight diagnostics contract."""

from __future__ import annotations

from typing import Any, Protocol


class StorageDiagnosticsPort(Protocol):
    def inspect(self) -> dict[str, Any]: ...
