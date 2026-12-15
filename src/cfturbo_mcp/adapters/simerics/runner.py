"""Background SimericsMP+ solver runner for GUI-built, include-SPRO cases."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from cfturbo_mcp.adapters.simerics.case import inspect_spro
from cfturbo_mcp.domain.errors import JobCancelled, SimericsRunError


def configure_iterations(spro_path: Path, iterations: int) -> dict[str, int]:
    if not 1 <= iterations <= 100000:
        raise SimericsRunError("iterations must be between 1 and 100000")
    text = spro_path.read_text(encoding="utf-8")
    pattern = re.compile(r'(<module\b[^>]*\btype\s*=\s*"share"[^>]*?\biteration\s*=\s*")\d+("[^>]*?\bsave_result_interval\s*=\s*")\d+("[^>]*>)', re.S)
    updated, count = pattern.subn(rf"\g<1>{iterations}\g<2>{iterations}\g<3>", text, count=1)
    if count != 1:
        raise SimericsRunError("could not locate the share-module iteration/save_result_interval controls in the GUI-saved SPRO")
    spro_path.write_text(updated, encoding="utf-8", newline="\n")
    return {"requested_iterations": iterations, "save_result_interval": iterations}


class SimericsRunner:
    def __init__(self, simerics_exe: Path) -> None:
        self.exe = simerics_exe

    def run(
        self, spro_path: Path, *, iterations: int, timeout_s: float,
        stdout_path: Path, stderr_path: Path,
        on_tick: Callable[[float], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_start: Callable[[int], None] | None = None,
        restart_from: Path | None = None,
    ) -> dict[str, Any]:
        spro_path = spro_path.resolve()
        case = inspect_spro(spro_path)
        if not case["mesh_ready"]:
            raise SimericsRunError(
                f"case is not a GUI-saved mesh-ready SPRO (state={case['mesh_state']}); run sim_mesh first"
            )
        workdir = spro_path.parent
        controls = configure_iterations(spro_path, iterations)
        started = time.monotonic()
        with stdout_path.open("wb") as out_handle, stderr_path.open("wb") as err_handle:
            # Normal solve targets the SPRO.  A continuation targets the saved
            # .sres result; Simerics reads the same-stem SPRO alongside it.
            run_argument = restart_from.name if restart_from is not None else spro_path.name
            proc = subprocess.Popen(
                [str(self.exe), "-run", run_argument], cwd=str(workdir),
                stdin=subprocess.DEVNULL, stdout=out_handle, stderr=err_handle,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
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
        duration_ms = int((time.monotonic() - started) * 1000)
        if cancelled:
            raise JobCancelled(f"SimericsMP+ run cancelled after {duration_ms / 1000:.0f}s")
        if timed_out:
            raise SimericsRunError(f"SimericsMP+ exceeded its {timeout_s:.0f}s wall-time limit and was killed")
        return {
            "solver_pid": proc.pid, "returncode_diagnostic_only": proc.returncode,
            "duration_ms": duration_ms, "timed_out": False,
            "stdout_log": str(stdout_path), "stderr_log": str(stderr_path), **controls,
        }


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Terminate Simerics and any helper children before falling back to kill."""
    if proc.poll() is None and hasattr(subprocess, "CREATE_NO_WINDOW"):
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=15, creationflags=subprocess.CREATE_NO_WINDOW, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
