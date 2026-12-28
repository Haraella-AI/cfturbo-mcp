"""Read-only Windows window enumeration and screenshot capture.

Nothing in this module activates, restores, moves, clicks or types into a
window. PrintWindow is preferred so another foreground window does not hide
the target; a visible-screen crop is only a reported fallback.
"""

from __future__ import annotations

import ctypes
import io
import os
from pathlib import Path
from typing import Any

import win32api
import win32gui
import win32process
import win32ui
from PIL import Image, ImageGrab

from cfturbo_mcp.modules.jobs.models import utc_now
from cfturbo_mcp.shared.errors import WindowCaptureError

PW_RENDERFULLCONTENT = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_DPI_AWARENESS_DONE = False


def _ensure_process_dpi_awareness() -> None:
    """Make window coordinates and capture pixels use physical screen units."""
    global _PROCESS_DPI_AWARENESS_DONE
    if _PROCESS_DPI_AWARENESS_DONE or os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    _PROCESS_DPI_AWARENESS_DONE = True


def _process_name(pid: int) -> str | None:
    try:
        handle = win32api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except Exception:
        return None
    try:
        return Path(win32process.GetModuleFileNameEx(handle, 0)).name
    except Exception:
        return None
    finally:
        win32api.CloseHandle(handle)


def _window_info(hwnd: int) -> dict[str, Any]:
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    return {
        "window_id": int(hwnd),
        "hwnd_hex": hex(hwnd),
        "title": win32gui.GetWindowText(hwnd),
        "class_name": win32gui.GetClassName(hwnd),
        "process_name": _process_name(int(pid)),
        "pid": int(pid),
        "minimized": bool(win32gui.IsIconic(hwnd)),
        "foreground": bool(win32gui.GetForegroundWindow() == hwnd),
        "bounds": {
            "left": int(left),
            "top": int(top),
            "right": int(right),
            "bottom": int(bottom),
            "width": int(right - left),
            "height": int(bottom - top),
        },
    }


def list_visible_windows() -> list[dict[str, Any]]:
    """List visible titled top-level windows in Windows' top-to-bottom order."""
    _ensure_process_dpi_awareness()
    rows: list[dict[str, Any]] = []

    def collect(hwnd: int, _extra: object) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        if not win32gui.GetWindowText(hwnd):
            return
        try:
            rows.append(_window_info(hwnd))
        except Exception:
            return

    win32gui.EnumWindows(collect, None)
    return rows


def _print_window_image(hwnd: int, width: int, height: int) -> tuple[Image.Image, str] | None:
    window_dc = None
    compatible_dc = None
    bitmap = None
    try:
        window_dc = win32gui.GetWindowDC(hwnd)
        source_dc = win32ui.CreateDCFromHandle(window_dc)
        compatible_dc = source_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source_dc, width, height)
        compatible_dc.SelectObject(bitmap)
        for flags, method in (
            (PW_RENDERFULLCONTENT, "print_window_full_content"),
            (0, "print_window_legacy"),
        ):
            result = ctypes.windll.user32.PrintWindow(hwnd, compatible_dc.GetSafeHdc(), flags)
            if not result:
                continue
            bits = bitmap.GetBitmapBits(True)
            image = Image.frombuffer("RGB", (width, height), bits, "raw", "BGRX", 0, 1).copy()
            # A successful call can still return a uniformly black canvas for
            # GPU/composited windows. Treat a fully uniform bitmap as unusable
            # so the caller can report the visible-screen fallback honestly.
            colors = image.convert("RGB").getcolors(maxcolors=2)
            if colors is not None and len(colors) <= 1:
                continue
            return image, method
        return None
    finally:
        if bitmap is not None:
            try:
                win32gui.DeleteObject(bitmap.GetHandle())
            except Exception:
                pass
        if compatible_dc is not None:
            try:
                compatible_dc.DeleteDC()
            except Exception:
                pass
        if window_dc is not None:
            try:
                win32gui.ReleaseDC(hwnd, window_dc)
            except Exception:
                pass


def _screen_region_image(bounds: dict[str, int]) -> Image.Image:
    try:
        image = ImageGrab.grab(
            bbox=(
                bounds["left"],
                bounds["top"],
                bounds["right"],
                bounds["bottom"],
            ),
            all_screens=True,
        )
    except Exception as exc:
        raise WindowCaptureError(f"visible-screen fallback failed: {exc}") from exc
    colors = image.convert("RGB").getcolors(maxcolors=2)
    if colors is not None and len(colors) <= 1:
        raise WindowCaptureError(
            "screen capture is uniformly blank; confirm the desktop is unlocked and the window is visible"
        )
    return image


def capture_window_png(hwnd: int) -> dict[str, Any]:
    """Capture one explicit window and return PNG bytes plus capture facts.

    Minimized/invalid windows return ``captured=False`` without restoring them.
    No foreground/window-position state is changed by this function.
    """
    _ensure_process_dpi_awareness()
    try:
        valid = bool(win32gui.IsWindow(int(hwnd)))
    except Exception:
        valid = False
    if not valid:
        raise WindowCaptureError(f"window not found: {hwnd}")
    info = _window_info(int(hwnd))
    captured_at = utc_now().isoformat()
    if not win32gui.IsWindowVisible(int(hwnd)):
        return {
            "captured": False,
            "reason": "window_not_visible",
            "window": info,
            "captured_at": captured_at,
            "manual_guidance": [
                "The window is not visible. Select a visible window from app_list_windows; "
                "if it is on another desktop or hidden, show it manually in Windows first."
            ],
        }
    if info["minimized"]:
        return {
            "captured": False,
            "reason": "window_minimized",
            "window": info,
            "captured_at": captured_at,
            "manual_guidance": [
                "The window is minimized and cannot be reliably captured without changing its "
                "state. Restore it manually in Windows, then call app_screenshot again."
            ],
        }
    bounds = info["bounds"]
    width, height = bounds["width"], bounds["height"]
    if width <= 0 or height <= 0:
        raise WindowCaptureError(f"window has no capturable area: {width}x{height}")

    printed = _print_window_image(int(hwnd), width, height)
    notes: list[str] = []
    if printed is not None:
        image, method = printed
    else:
        image = _screen_region_image(bounds)
        method = "visible_screen_region"
        notes.append(
            "PrintWindow returned no usable bitmap; captured the visible desktop region. "
            "Overlapping windows may appear and covered pixels are not recoverable."
        )
    png = io.BytesIO()
    image.save(png, format="PNG", optimize=False)
    return {
        "captured": True,
        "window": info,
        "captured_at": captured_at,
        "capture_method": method,
        "notes": notes,
        "width": image.width,
        "height": image.height,
        "png_bytes": png.getvalue(),
    }
