"""Background SimericsMP+ solver runner for GUI-built, include-SPRO cases."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from cfturbo_mcp.adapters.simerics.case import inspect_spro
from cfturbo_mcp.domain.errors import SimericsRunError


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
            proc = subprocess.Popen(
                [str(self.exe), "-run", spro_path.name], cwd=str(workdir),
                stdin=subprocess.DEVNULL, stdout=out_handle, stderr=err_handle,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            last_tick = 0.0
            timed_out = False
            while proc.poll() is None:
                elapsed = time.monotonic() - started
                if elapsed > timeout_s:
                    timed_out = True
                    proc.kill()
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
                proc.kill()
        duration_ms = int((time.monotonic() - started) * 1000)
        if timed_out:
            raise SimericsRunError(f"SimericsMP+ exceeded its {timeout_s:.0f}s wall-time limit and was killed")
        return {
            "solver_pid": proc.pid, "returncode_diagnostic_only": proc.returncode,
            "duration_ms": duration_ms, "timed_out": False,
            "stdout_log": str(stdout_path), "stderr_log": str(stderr_path), **controls,
        }
