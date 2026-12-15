"""Content-addressed immutable artifact store below ``<state_dir>/artifacts``."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import secrets
import shutil
from pathlib import Path

from cfturbo_mcp.domain.artifacts import ArtifactRef
from cfturbo_mcp.domain.errors import ArtifactError


class ArtifactStore:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir.resolve()
        self.root = self.state_dir / "artifacts" / "sha256"
        self.root.mkdir(parents=True, exist_ok=True)

    def _relative_path(self, digest: str) -> Path:
        return Path("artifacts") / "sha256" / digest[:2] / digest

    def full_path(self, ref: ArtifactRef) -> Path:
        candidate = (self.state_dir / ref.path).resolve()
        try:
            candidate.relative_to(self.root.resolve())
        except ValueError as exc:
            raise ArtifactError("artifact path is outside the content-addressed store") from exc
        return candidate

    def verify(self, ref: ArtifactRef) -> bool:
        path = self.full_path(ref)
        if not path.is_file():
            return False
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        return size == ref.size_bytes and digest.hexdigest() == ref.sha256

    def put_file(self, source: Path, role: str) -> ArtifactRef:
        source = Path(source)
        if not source.is_file():
            raise ArtifactError(f"artifact source is not a file: {source}")
        digest = hashlib.sha256()
        size = 0
        with source.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        hexdigest = digest.hexdigest()
        relative = self._relative_path(hexdigest).as_posix()
        destination = self.state_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            temporary = destination.with_name(destination.name + f".{secrets.token_hex(4)}.tmp")
            try:
                shutil.copyfile(source, temporary)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        media_type = mimetypes.guess_type(source.name)[0]
        return ArtifactRef(
            role=role,
            path=relative,
            sha256=hexdigest,
            size_bytes=size,
            media_type=media_type,
            original_name=source.name,
        )

    def put_bytes(
        self,
        data: bytes,
        role: str,
        *,
        media_type: str | None = None,
        original_name: str | None = None,
    ) -> ArtifactRef:
        digest = hashlib.sha256(data).hexdigest()
        relative = self._relative_path(digest).as_posix()
        destination = self.state_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            temporary = destination.with_name(destination.name + f".{secrets.token_hex(4)}.tmp")
            try:
                temporary.write_bytes(data)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        return ArtifactRef(
            role=role,
            path=relative,
            sha256=digest,
            size_bytes=len(data),
            media_type=media_type,
            original_name=original_name,
        )
