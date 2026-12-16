from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from cfturbo_mcp.adapters.windows import screenshot as adapter
from cfturbo_mcp.application.desktop_capture import DesktopCaptureService
from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import WindowCaptureError


def _png_bytes(width: int = 32, height: int = 24, color: tuple[int, int, int] = (12, 34, 56)) -> bytes:
    stream = BytesIO()
    Image.new("RGB", (width, height), color).save(stream, format="PNG")
    return stream.getvalue()


class FakeCapture:
    def __init__(self) -> None:
        self.last_window: int | None = None
        self.result: dict[str, object] = {
            "captured": True,
            "window": {"window_id": 123, "title": "fixture", "minimized": False},
            "captured_at": "2026-12-16T00:00:00+00:00",
            "capture_method": "print_window_full_content",
            "notes": [],
            "width": 32,
            "height": 24,
            "png_bytes": _png_bytes(),
        }

    def list_visible_windows(self):
        return [
            {
                "window_id": 123,
                "title": "fixture window",
                "process_name": "fixture.exe",
                "minimized": False,
            }
        ]

    def capture_window_png(self, hwnd: int):
        self.last_window = hwnd
        return dict(self.result)


def _runtime(tmp_path: Path):
    return build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))


def test_list_windows_and_screenshot_store_immutable_png_artifact(tmp_path):
    runtime = _runtime(tmp_path)
    fake = FakeCapture()
    service = DesktopCaptureService(fake, runtime.artifact_store)
    listing = service.list_windows()
    assert listing["count"] == 1
    assert listing["windows"][0]["window_id"] == 123
    assert listing["listed_at"]

    result = service.screenshot(123)
    assert fake.last_window == 123
    assert result["captured"] is True
    assert "png_bytes" not in result
    image = result["image"]
    saved = Path(image["absolute_path"])
    raw = saved.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    assert image["artifact"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert image["artifact"]["size_bytes"] == len(raw)
    assert image["format"] == "png" and image["width"] == 32 and image["height"] == 24
    loaded = Image.open(BytesIO(raw))
    assert loaded.size == (32, 24) and loaded.format == "PNG"
    assert result["capture_method"] == "print_window_full_content"


def test_service_passes_through_minimized_result_without_artifact(tmp_path):
    runtime = _runtime(tmp_path)
    fake = FakeCapture()
    fake.result = {
        "captured": False,
        "reason": "window_minimized",
        "window": {"window_id": 123, "minimized": True},
        "captured_at": "2026-12-16T00:00:00+00:00",
        "manual_guidance": ["Restore it manually."],
    }
    service = DesktopCaptureService(fake, runtime.artifact_store)
    result = service.screenshot(123)
    assert result["captured"] is False
    assert result["reason"] == "window_minimized"
    assert "image" not in result
    assert result["manual_guidance"] == ["Restore it manually."]


def _fake_window(monkeypatch, *, visible: bool = True, minimized: bool = False, valid: bool = True):
    monkeypatch.setattr(adapter.win32gui, "IsWindow", lambda hwnd: valid)
    monkeypatch.setattr(adapter.win32gui, "IsWindowVisible", lambda hwnd: visible)
    info = {
        "window_id": 123,
        "hwnd_hex": "0x7b",
        "title": "fixture",
        "class_name": "FixtureWindow",
        "process_name": "fixture.exe",
        "pid": 9,
        "foreground": False,
        "minimized": minimized,
        "bounds": {"left": 10, "top": 20, "right": 50, "bottom": 60, "width": 40, "height": 40},
    }
    monkeypatch.setattr(adapter, "_window_info", lambda hwnd: info)

    def forbidden(*args, **kwargs):
        raise AssertionError("capture must not activate or restore a window")

    monkeypatch.setattr(adapter.win32gui, "SetForegroundWindow", forbidden)
    monkeypatch.setattr(adapter.win32gui, "ShowWindow", forbidden)
    return info


def test_capture_invalid_missing_visible_and_minimized_windows_never_restore(monkeypatch):
    _fake_window(monkeypatch, valid=False)
    with pytest.raises(WindowCaptureError, match="window not found"):
        adapter.capture_window_png(123)

    _fake_window(monkeypatch, visible=False)
    result = adapter.capture_window_png(123)
    assert result["captured"] is False and result["reason"] == "window_not_visible"
    assert "manual_guidance" in result and "png_bytes" not in result

    _fake_window(monkeypatch, minimized=True)
    result = adapter.capture_window_png(123)
    assert result["captured"] is False and result["reason"] == "window_minimized"
    assert any("Restore it manually" in line for line in result["manual_guidance"])
    assert "png_bytes" not in result


def test_capture_uses_reported_desktop_fallback_when_printwindow_blank(monkeypatch):
    _fake_window(monkeypatch)
    monkeypatch.setattr(adapter, "_print_window_image", lambda hwnd, width, height: None)
    monkeypatch.setattr(
        adapter,
        "_screen_region_image",
        lambda bounds: Image.new("RGB", (bounds["width"], bounds["height"]), (90, 120, 150)),
    )
    result = adapter.capture_window_png(123)
    assert result["captured"] is True
    assert result["capture_method"] == "visible_screen_region"
    assert any("Overlapping windows may appear" in note for note in result["notes"])
    image = Image.open(BytesIO(result["png_bytes"]))
    assert image.size == (40, 40)
    assert image.getpixel((0, 0)) == (90, 120, 150)


def test_capture_prefers_printwindow_without_fallback_or_note(monkeypatch):
    _fake_window(monkeypatch)
    expected = Image.new("RGB", (40, 40), (1, 2, 3))
    monkeypatch.setattr(
        adapter,
        "_print_window_image",
        lambda hwnd, width, height: (expected, "print_window_full_content"),
    )

    def fallback_must_not_run(bounds):
        raise AssertionError("screen fallback should not run after usable PrintWindow image")

    monkeypatch.setattr(adapter, "_screen_region_image", fallback_must_not_run)
    result = adapter.capture_window_png(123)
    assert result["capture_method"] == "print_window_full_content"
    assert result["notes"] == []
    assert result["width"] == 40 and result["height"] == 40
    assert result["window"]["window_id"] == 123


def test_runtime_exposes_desktop_capture_service(tmp_path):
    runtime = _runtime(tmp_path)
    # Avoid enumerating the host desktop in this contract test.
    runtime.desktop_capture.adapter = FakeCapture()
    assert runtime.desktop_capture.list_windows()["count"] == 1
