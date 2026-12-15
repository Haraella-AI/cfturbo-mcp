"""Ports for CFturbo batch codecs, project inspection and terminal dispatch."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class CfturboCodecPort(Protocol):
    def parse_project_values(self, cft_path: Path) -> dict[str, object]: ...

    def parse_result(self, path: Path) -> dict[str, object]: ...

    def read_version(self, cft_path: Path) -> str: ...

    def render_update_batch(
        self,
        *,
        input_file: str,
        output_file: str,
        updates_internal: dict[tuple[tuple[str, ...], str], float],
        version: str = "2026.2",
    ) -> str: ...
