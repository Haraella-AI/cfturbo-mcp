"""Read-only window enumeration and application screenshot tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError


def register_desktop_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="app_list_windows",
        description=(
            "List currently visible titled top-level Windows windows in top-to-bottom order: "
            "window_id, title, class, process name/PID, minimized/foreground flags and bounds. "
            "Read-only: never activates, restores or moves windows."
        ),
    )
    def app_list_windows() -> dict[str, Any]:
        try:
            return runtime.desktop_capture.list_windows()
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="app_screenshot",
        description=(
            "Capture one explicitly selected currently visible window by window_id from "
            "app_list_windows. Read-only: never sends input, focuses, restores or moves a window. "
            "Saves an immutable PNG artifact and returns window/capture facts plus the image when "
            "include_image is true. Uses PrintWindow when usable and otherwise reports a visible-"
            "screen crop (which may include overlapping windows). A minimized window returns "
            "captured=false with manual guidance; it is not restored."
        ),
    )
    def app_screenshot(
        window_id: Annotated[int, Field(gt=0, description="Window id returned by app_list_windows")],
        include_image: Annotated[
            bool, Field(description="Return the saved PNG as MCP image content in addition to metadata")
        ] = True,
    ) -> Any:
        try:
            result = runtime.desktop_capture.screenshot(window_id)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
        if include_image and result.get("captured"):
            image = result["image"]
            return [result, Image(path=image["absolute_path"], format="png")]
        return result
