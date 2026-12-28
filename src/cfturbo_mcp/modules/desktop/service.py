"""Read-only application window listing/screenshot service."""

from __future__ import annotations

from typing import Any

from cfturbo_mcp.modules.desktop.ports import DesktopCapturePort
from cfturbo_mcp.modules.jobs.models import utc_now
from cfturbo_mcp.shared.ports import ArtifactStorePort


class DesktopCaptureService:
    def __init__(self, adapter: DesktopCapturePort, artifacts: ArtifactStorePort) -> None:
        self.adapter = adapter
        self.artifacts = artifacts

    def list_windows(self) -> dict[str, Any]:
        windows = self.adapter.list_visible_windows()
        return {"listed_at": utc_now().isoformat(), "count": len(windows), "windows": windows}

    def screenshot(self, window_id: int) -> dict[str, Any]:
        result = self.adapter.capture_window_png(int(window_id))
        png = result.pop("png_bytes", None)
        if not result.get("captured") or not isinstance(png, bytes):
            return result
        reference = self.artifacts.put_bytes(
            png,
            "screenshot.window.png",
            media_type="image/png",
            original_name=f"window_{int(window_id)}.png",
        )
        if not self.artifacts.verify(reference):
            raise RuntimeError("saved screenshot artifact failed hash verification")
        result["image"] = {
            "artifact": reference.model_dump(mode="json"),
            "absolute_path": str(self.artifacts.full_path(reference)),
            "format": "png",
            "width": result["width"],
            "height": result["height"],
        }
        return result
