"""First-mesh builder for a freshly exported CFturbo case.

Headless first-time meshing triggers MGI projection errors; a GUI-built and
saved SGrd runs cleanly afterwards.  This adapter starts SimericsMP+ GUI on
the isolated export, waits for automatic volume meshing to become idle, sends
Ctrl+S, verifies the rewritten include-SPRO + SGrd, and closes the GUI.
It deliberately does not synthesize or repair geometry/mesh data itself.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cfturbo_mcp.adapters.simerics.case import contained_path, inspect_spro, sole_sgrd_include
from cfturbo_mcp.adapters.simerics.runner import _kill_process_tree
from cfturbo_mcp.adapters.windows.processes import KillOnCloseJob
from cfturbo_mcp.domain.errors import JobCancelled, SimericsMeshError


class GuiMeshBuilder:
    def __init__(self, simerics_exe: Path) -> None:
        self.exe = simerics_exe

    @staticmethod
    def _visible_windows(pid: int) -> list[tuple[int, str]]:
        import win32gui
        import win32process

        result: list[tuple[int, str]] = []

        def callback(hwnd: int, _: object) -> None:
            if not win32gui.IsWindowVisible(hwnd):
                return
            try:
                _, window_pid = win32process.GetWindowThreadProcessId(hwnd)
                if window_pid == pid:
                    result.append((hwnd, win32gui.GetWindowText(hwnd)))
            except Exception:
                return

        win32gui.EnumWindows(callback, None)
        return result

    @staticmethod
    def _cpu_seconds(pid: int) -> float:
        import win32api
        import win32process

        handle = win32api.OpenProcess(0x0400 | 0x0010, False, pid)  # QUERY_INFORMATION | VM_READ
        try:
            times = win32process.GetProcessTimes(handle)
            if isinstance(times, dict):
                # pywin32 returns 100-ns FILETIME integers keyed by name.
                return float(times["KernelTime"] + times["UserTime"]) / 10_000_000.0
            return float(times[2]) + float(times[3])
        finally:
            win32api.CloseHandle(handle)

    @staticmethod
    def _press_save(hwnd: int) -> bool:
        import win32api
        import win32con
        import win32gui

        try:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        time.sleep(0.2)
        try:
            if win32gui.GetForegroundWindow() != hwnd:
                # Never broadcast Ctrl+S into someone else's foreground app.
                return False
        except Exception:
            return False
        vk_control, vk_s, key_up = 0x11, 0x53, win32con.KEYEVENTF_KEYUP
        win32api.keybd_event(vk_control, 0, 0, 0)
        try:
            time.sleep(0.05)
            win32api.keybd_event(vk_s, 0, 0, 0)
            time.sleep(0.05)
            win32api.keybd_event(vk_s, 0, key_up, 0)
        finally:
            win32api.keybd_event(vk_control, 0, key_up, 0)
        return True

    @staticmethod
    def _close(proc: subprocess.Popen[bytes], hwnd: int | None) -> None:
        if proc.poll() is None and hwnd is not None:
            try:
                import win32con
                import win32gui

                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def build(
        self, spro_path: Path, *, timeout_s: float = 600.0, should_cancel: Callable[[], bool] | None = None
    ) -> dict[str, Any]:

        spro_path = spro_path.resolve()
        before = inspect_spro(spro_path)
        if before["mesh_state"] != "needs_gui_first_mesh":
            raise SimericsMeshError(
                f"sim_mesh requires a fresh CFturbo export in needs_gui_first_mesh state; got {before['mesh_state']}"
            )
        workdir = spro_path.parent
        stdout_path = workdir / "sim-gui.stdout.log"
        stderr_path = workdir / "sim-gui.stderr.log"
        started = time.monotonic()
        deadline = started + timeout_s
        hwnd: int | None = None
        proc: subprocess.Popen[bytes] | None = None
        job_guard: KillOnCloseJob | None = None
        try:
            with stdout_path.open("wb") as out_handle, stderr_path.open("wb") as err_handle:
                proc = subprocess.Popen(
                    [str(self.exe), str(spro_path)],
                    cwd=str(workdir),
                    stdin=subprocess.DEVNULL,
                    stdout=out_handle,
                    stderr=err_handle,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
                )
            job_guard = KillOnCloseJob()
            if not job_guard.assign(proc):
                raise SimericsMeshError("could not bind SimericsMP+ GUI to a kill-on-close Windows Job Object")
            # Phase 1: wait for the project window (not the initial splash).
            title = ""
            while time.monotonic() < deadline:
                if should_cancel is not None and should_cancel():
                    raise JobCancelled("GUI meshing cancelled while waiting for the project window")
                if proc.poll() is not None:
                    raise SimericsMeshError(f"Simerics GUI exited before meshing (exit={proc.returncode})")
                windows = self._visible_windows(proc.pid)
                for candidate, candidate_title in windows:
                    if spro_path.name.lower() in candidate_title.lower():
                        hwnd, title = candidate, candidate_title
                        break
                if hwnd:
                    break
                time.sleep(0.5)
            if not hwnd:
                raise SimericsMeshError("timed out waiting for the Simerics project window")

            # Phase 2: wait for automatic meshing to finish. The title appears
            # before all three volumes are built, so require a quiet CPU window.
            quiet = 0
            previous = self._cpu_seconds(proc.pid)
            while time.monotonic() < deadline:
                time.sleep(1.0)
                if should_cancel is not None and should_cancel():
                    raise JobCancelled("GUI meshing cancelled while building the volume mesh")
                if proc.poll() is not None:
                    raise SimericsMeshError(f"Simerics GUI exited while building mesh (exit={proc.returncode})")
                current = self._cpu_seconds(proc.pid)
                delta = current - previous
                previous = current
                quiet = quiet + 1 if delta < 0.12 else 0
                if quiet >= 3:
                    break
            else:
                raise SimericsMeshError("timed out waiting for automatic GUI meshing to become idle")

            # Phase 3: save, then wait for rewritten include-SPRO and SGrd.
            last_save = 0.0
            saved: dict[str, Any] | None = None
            while time.monotonic() < deadline:
                if should_cancel is not None and should_cancel():
                    raise JobCancelled("GUI meshing cancelled while saving the mesh")
                now = time.monotonic()
                if now - last_save >= 4.0:
                    self._press_save(hwnd)
                    last_save = now
                try:
                    after = inspect_spro(spro_path)
                except (OSError, ValueError):
                    after = None
                if after and after["mesh_ready"] and after["sha256"] != before["sha256"]:
                    try:
                        sgrd = contained_path(workdir, str(sole_sgrd_include(after)["name"]))
                        size1 = sgrd.stat().st_size
                    except (OSError, ValueError):
                        sgrd = None
                        size1 = -1
                    if sgrd is not None:
                        time.sleep(0.8)
                        after2 = inspect_spro(spro_path)
                        if (
                            after2["mesh_ready"]
                            and sgrd.stat().st_size == size1
                            and after2["sha256"] == after["sha256"]
                            and size1 > 1_000_000
                        ):
                            saved = after2
                            break
                if proc.poll() is not None and saved is None:
                    raise SimericsMeshError(f"Simerics GUI exited before save completed (exit={proc.returncode})")
                time.sleep(0.5)
            if saved is None:
                raise SimericsMeshError("timed out waiting for GUI-built SGrd and rewritten include-SPRO")
            sgrd_path = contained_path(workdir, str(sole_sgrd_include(saved)["name"]))
            return {
                "gui_pid": proc.pid,
                "gui_title": title,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "before_spro_sha256": before["sha256"],
                "after_spro_sha256": saved["sha256"],
                "sgrd": str(sgrd_path),
                "sgrd_bytes": sgrd_path.stat().st_size,
                "stdout_log": str(stdout_path),
                "stderr_log": str(stderr_path),
                "mesh_state": saved["mesh_state"],
                "stl_count": before["stl_count"],
                "note": (
                    "First volume mesh built and saved by user-visible SimericsMP+ GUI; "
                    "SGrd is required for clean CLI runs."
                ),
            }
        finally:
            if proc is not None:
                self._close(proc, hwnd)
            if job_guard is not None:
                job_guard.close()
