"""Artifact references shared by jobs, designs and simulation runs."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field

SHA256_PATTERN = r"^[0-9a-f]{64}$"


class ArtifactRef(BaseModel):
    """An immutable file stored below the server's state directory."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str = Field(min_length=1, max_length=80, description="Logical role, for example baseline.out")
    path: str = Field(min_length=1, description="POSIX-style path relative to the state directory")
    sha256: str = Field(pattern=SHA256_PATTERN)
    size_bytes: int = Field(ge=0)
    media_type: str | None = None
    original_name: str | None = None


def is_sha256(value: str) -> bool:
    return bool(re.fullmatch(SHA256_PATTERN, value))
