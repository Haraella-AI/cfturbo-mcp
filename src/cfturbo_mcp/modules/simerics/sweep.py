"""Shared execution of one fixed-mesh sweep point for curves and NPSH jobs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from cfturbo_mcp.modules.jobs.ports import JobRuntimePort
from cfturbo_mcp.modules.simerics.ports import SimericsExperimentPlatformPort
from cfturbo_mcp.shared.errors import SimericsRunError
from cfturbo_mcp.shared.ports import ArtifactStorePort


def run_sweep_point(
    *,
    platform: SimericsExperimentPlatformPort,
    jobs: JobRuntimePort,
    artifacts: ArtifactStorePort,
    job_id: str,
    dest: Path,
    iterations: int,
    timeout_s: float,
    save_result_interval: int | None,
    recent_window: int,
    on_tick: Callable[[float], None],
    label: str,
    artifact_prefix: str,
) -> dict[str, Any]:
    """Run, attach, mechanically assess and analyze one sweep point identically."""
    point_dir = dest.parent
    stem = dest.stem
    out_path = point_dir / f"{stem}.out"
    integrals_path = point_dir / f"{stem}_integrals.txt"
    sres_path = point_dir / f"{stem}.sres"
    stdout_path = point_dir / "sim.stdout.log"
    stderr_path = point_dir / "sim.stderr.log"

    def attach(path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            jobs.attach_artifact(job_id, artifacts.put_file(path, role))

    run_info: dict[str, Any] | None = None
    run_error: BaseException | None = None
    try:
        run_info = platform.run_solver(
            dest,
            iterations=iterations,
            timeout_s=timeout_s,
            save_result_interval=save_result_interval,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            on_tick=on_tick,
            should_cancel=lambda: jobs.cancellation_requested(job_id),
            on_start=lambda pid: jobs.update_job(job_id, solver_pid=pid),
        )
    except BaseException as exc:
        run_error = exc
    finally:
        for suffix, role in (
            (".out", "out"),
            ("_integrals.txt", "integrals.txt"),
            (".sres", "sres"),
            ("_points.txt", "points.txt"),
        ):
            attach(point_dir / f"{stem}{suffix}", f"{artifact_prefix}.{role}")
        attach(stdout_path, f"{artifact_prefix}.stdout.log")
        attach(stderr_path, f"{artifact_prefix}.stderr.log")
    if run_error is not None:
        raise run_error
    assert run_info is not None
    if not out_path.is_file() or not integrals_path.is_file():
        raise SimericsRunError(f"{label}: expected solver result files are missing")
    try:
        assessment = platform.assess_run(out_path, integrals_path, stderr_path, iterations)
        if not assessment["mechanical_ok"]:
            raise SimericsRunError(f"{label} failed integrity checks: " + "; ".join(assessment["issues"]))
        analysis = platform.analyze_history(
            out_path,
            integrals_path,
            stderr_path,
            iterations,
            recent_window=recent_window,
        )
    except SimericsRunError:
        raise
    except (OSError, ValueError) as exc:
        raise SimericsRunError(f"{label}: cannot parse solver results: {exc}") from exc
    return {
        "run_info": run_info,
        "assessment": assessment,
        "analysis": analysis,
        "out_path": out_path,
        "integrals_path": integrals_path,
        "sres_path": sres_path,
        "stdout_path": stdout_path,
        "stderr_path": stderr_path,
    }
