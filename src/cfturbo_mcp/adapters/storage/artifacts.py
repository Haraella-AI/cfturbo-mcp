"""Content-addressed immutable artifact store below ``<state_dir>/artifacts``."""

from __future__ import annotations

import hashlib
import mimetypes
import os
import secrets
import time
from pathlib import Path

from cfturbo_mcp.domain.artifacts import ArtifactRef
from cfturbo_mcp.domain.errors import ArtifactError


class ArtifactStore:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir.resolve()
        self.root = self.state_dir / "artifacts" / "sha256"
        self.root.mkdir(parents=True, exist_ok=True)
        self._cleanup_stale_temp_files()

    def _cleanup_stale_temp_files(self, max_age_seconds: float = 3600.0) -> None:
        cutoff = time.time() - max_age_seconds
        for candidate in self.root.rglob("*.tmp"):
            try:
                if candidate.is_file() and candidate.stat().st_mtime < cutoff:
                    candidate.unlink(missing_ok=True)
            except OSError:
                continue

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
        return self._matches(path, ref.sha256, ref.size_bytes)

    @staticmethod
    def _matches(path: Path, digest_hex: str, size_bytes: int) -> bool:
        if not path.is_file() or path.stat().st_size != size_bytes:
            return False
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        return size == size_bytes and digest.hexdigest() == digest_hex

    def put_file(self, source: Path, role: str) -> ArtifactRef:
        source = Path(source)
        if not source.is_file():
            raise ArtifactError(f"artifact source is not a file: {source}")
        digest = hashlib.sha256()
        size = 0
        # Hash the bytes while writing the temporary blob.  Hashing and
        # copying in separate passes could store new bytes under the old hash.
        temporary = self.root / f".ingest-{secrets.token_hex(8)}.tmp"
        temporary.parent.mkdir(parents=True, exist_ok=True)
        try:
            with source.open("rb") as reader, temporary.open("wb") as writer:
                for chunk in iter(lambda: reader.read(1024 * 1024), b""):
                    digest.update(chunk)
                    size += len(chunk)
                    writer.write(chunk)
                writer.flush()
                os.fsync(writer.fileno())
            hexdigest = digest.hexdigest()
            relative = self._relative_path(hexdigest).as_posix()
            destination = self.state_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not (destination.exists() and self._matches(destination, hexdigest, size)):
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
        if not (destination.exists() and self._matches(destination, digest, len(data))):
            temporary = destination.with_name(destination.name + f".{secrets.token_hex(4)}.tmp")
            try:
                temporary.write_bytes(data)
                with temporary.open("rb+") as handle:
                    os.fsync(handle.fileno())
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

    def gc_unreferenced(self, referenced_paths: set[str], cutoff_timestamp: float) -> int:
        """Delete old blobs no remaining job references; never touch newer data."""
        removed = 0
        if not self.root.is_dir():
            return removed
        for candidate in self.root.rglob("*"):
            try:
                if not candidate.is_file():
                    continue
                relative = candidate.relative_to(self.state_dir).as_posix()
                if relative in referenced_paths:
                    continue
                if candidate.stat().st_mtime < cutoff_timestamp:
                    candidate.unlink()
                    removed += 1
            except OSError:
                continue
        return removed
