"""Immutable CFturbo design snapshots and their parent-child lineage."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cfturbo_mcp.domain.artifacts import ArtifactRef

DESIGN_ID_PATTERN = r"^dsg_[0-9a-f]{16}$"
DesignOrigin = Literal["register", "fork", "update"]


class DesignRecord(BaseModel):
    """One immutable design revision. Every child is candidate lineage."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=DESIGN_ID_PATTERN)
    parent_design_id: str | None = Field(default=None, pattern=DESIGN_ID_PATTERN)
    label: str = Field(min_length=1, max_length=160)
    note: str | None = Field(default=None, max_length=2000)
    origin: DesignOrigin
    artifact: ArtifactRef
    version: str
    created_at: datetime
    created_by_job_id: str | None = None
    changes: dict[str, Any] | None = None
