"""Background SimericsMP+ solver runner for GUI-built, include-SPRO cases."""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cfturbo_mcp.integrations.simerics.case import (
    inspect_spro,
    refresh_mesh_manifest_spro_hash,
    verify_mesh_binding,
)
from cfturbo_mcp.integrations.windows.processes import KillOnCloseJob
from cfturbo_mcp.modules.simerics.limits import MAX_STAGE_ITERATIONS
from cfturbo_mcp.shared.errors import JobCancelled, SimericsRunError


def configure_iterations(
    spro_path: Path,
    iterations: int,
    save_result_interval: int | None = None,
) -> dict[str, int | None]:
    """Change only explicitly requested controls; never infer save frequency from iterations."""
    if not 1 <= iterations <= MAX_STAGE_ITERATIONS:
        raise SimericsRunError(f"iterations must be between 1 and {MAX_STAGE_ITERATIONS}")
    text = spro_path.read_text(encoding="utf-8")
    tag = re.search(r'<module\b[^>]*\btype\s*=\s*"share"[^>]*>', text, re.S)
    if tag is None:
        raise SimericsRunError("could not locate the share module in the GUI-saved SPRO")
    original_tag = tag.group(0)
    changed_tag, count = re.subn(r'(\biteration\s*=\s*")\d+(")', rf"\g<1>{iterations}\g<2>", original_tag, count=1)
    if count != 1:
        raise SimericsRunError("could not locate the iteration control in the share module")
    if save_result_interval is not None:
        if not 1 <= save_result_interval <= 100000:
            raise SimericsRunError("save_result_interval must be between 1 and 100000")
        changed_tag, count = re.subn(
            r'(\bsave_result_interval\s*=\s*")\d+(")', rf"\g<1>{save_result_interval}\g<2>", changed_tag, count=1
        )
        if count != 1:
            raise SimericsRunError("could not locate save_result_interval in the share module")
    updated = text[: tag.start()] + changed_tag + text[tag.end() :]
    actual_match = re.search(r'\bsave_result_interval\s*="(\d+)"', changed_tag)
    actual = int(actual_match.group(1)) if actual_match else None
    spro_path.write_text(updated, encoding="utf-8", newline="\n")
    return {"requested_iterations": iterations, "save_result_interval": actual}


class SimericsRunner:
    def __init__(self, simerics_exe: Path) -> None:
        self.exe = simerics_exe

    def run(
        self,
        spro_path: Path,
        *,
        iterations: int,
        timeout_s: float,
        stdout_path: Path,
        stderr_path: Path,
        save_result_interval: int | None = None,
        on_tick: Callable[[float], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_start: Callable[[int], None] | None = None,
        restart_from: Path | None = None,
    ) -> dict[str, Any]:
        spro_path = spro_path.resolve()
        case = inspect_spro(spro_path)
        if not case["mesh_ready"]:
            raise SimericsRunError(
                f"case is not a GUI-saved mesh-ready SPRO (state={case['mesh_state']}); "
                "finish the manual GUI first mesh and adopt it with sim_adopt_gui_mesh"
            )
        try:
            verify_mesh_binding(spro_path, case)
        except ValueError as exc:
            raise SimericsRunError(f"mesh binding check failed: {exc}") from exc
        workdir = spro_path.parent
        controls = configure_iterations(spro_path, iterations, save_result_interval)
        refresh_mesh_manifest_spro_hash(spro_path)
        started = time.monotonic()
        with stdout_path.open("wb") as out_handle, stderr_path.open("wb") as err_handle:
            # Normal solve targets the SPRO.  A continuation targets the saved
            # .sres result; Simerics reads the same-stem SPRO alongside it.
            run_argument = restart_from.name if restart_from is not None else spro_path.name
            proc = subprocess.Popen(
                [str(self.exe), "-run", run_argument],
                cwd=str(workdir),
                stdin=subprocess.DEVNULL,
                stdout=out_handle,
                stderr=err_handle,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            job_guard = KillOnCloseJob()
            if not job_guard.assign(proc):
                _kill_process_tree(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                raise SimericsRunError("could not bind SimericsMP+ to a kill-on-close Windows Job Object")
            try:
                if on_start is not None:
                    try:
                        on_start(proc.pid)
                    except Exception:
                        _kill_process_tree(proc)
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            pass
                        raise
                last_tick = 0.0
                timed_out = False
                cancelled = False
                while proc.poll() is None:
                    elapsed = time.monotonic() - started
                    if should_cancel is not None and should_cancel():
                        cancelled = True
                        _kill_process_tree(proc)
                        break
                    if elapsed > timeout_s:
                        timed_out = True
                        _kill_process_tree(proc)
                        break
                    if on_tick is not None and elapsed - last_tick >= 2.0:
                        try:
                            on_tick(elapsed)
                        except Exception:
                            pass
                        last_tick = elapsed
                    time.sleep(0.25)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    _kill_process_tree(proc)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
            except BaseException:
                # A callback/database failure must never release the shared
                # resource lock while its solver keeps running.
                if proc.poll() is None:
                    _kill_process_tree(proc)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                raise
            finally:
                job_guard.close()
        duration_ms = int((time.monotonic() - started) * 1000)
        if cancelled:
            raise JobCancelled(f"SimericsMP+ run cancelled after {duration_ms / 1000:.0f}s")
        if timed_out:
            raise SimericsRunError(f"SimericsMP+ exceeded its {timeout_s:.0f}s wall-time limit and was killed")
        return {
            "solver_pid": proc.pid,
            "returncode_diagnostic_only": proc.returncode,
            "duration_ms": duration_ms,
            "timed_out": False,
            "stdout_log": str(stdout_path),
            "stderr_log": str(stderr_path),
            **controls,
        }


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Terminate Simerics and any helper children before falling back to kill."""
    if proc.poll() is None and hasattr(subprocess, "CREATE_NO_WINDOW"):
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
