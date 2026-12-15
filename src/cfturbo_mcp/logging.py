"""Small logging setup.  stdio transport means logs must never go to stdout."""

from __future__ import annotations

import logging
import sys
from pathlib import Path


def configure_logging(level: str, log_dir: Path | None = None) -> None:
    logger = logging.getLogger("cfturbo_mcp")
    logger.setLevel(level.upper())
    logger.propagate = False
    if logger.handlers:
        return
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(formatter)
    logger.addHandler(stderr_handler)
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_dir / "mcp.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
