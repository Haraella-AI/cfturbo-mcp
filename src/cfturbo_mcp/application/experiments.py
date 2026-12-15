"""Multi-operating-point performance experiment on one fixed GUI-built mesh."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

from cfturbo_mcp.adapters.simerics.case import inspect_spro, sha256_file
from cfturbo_mcp.adapters.simerics.results import analyze_history, assess_run
from cfturbo_mcp.adapters.simerics.runner import SimericsRunner
from cfturbo_mcp.adapters.storage.artifacts import ArtifactStore
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import SimericsRunError
from cfturbo_mcp.domain.jobs import JobRecord
from cfturbo_mcp.jobs.service import JobService


def normalize_flows(flows: list[float], *, max_points: int = 16) -> list[float]:
    if not flows:
        raise SimericsRunError("flow point list must not be empty")
    if len(flows) > max_points:
        raise SimericsRunError(f"at most {max_points} flow points are allowed per curve job")
    values = []
    for raw in flows:
        value = float(raw)
        if not math.isfinite(value) or value <= 0:
            raise SimericsRunError("all flow points must be finite and greater than zero")
        values.append(value)
    if len(set(values)) != len(values):
        raise SimericsRunError("duplicate flow points are not allowed")
    return sorted(values)


def build_curve_summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    if not points:
        raise SimericsRunError("curve has no completed points")
    smoke = any(point["iterations"] < 50 for point in points)
    all_review = all(
        point["convergence_status"] in {"stable_early_stop_candidate", "stable_at_iteration_limit"}
        and point["engineering_performance_claim"] == "requires_engineering_review"
        for point in points
    )
    if smoke:
        status, claim = "smoke_only_not_for_engineering", "not_authorized"
    elif all_review:
        status, claim = "stable_review_candidates_not_certified", "requires_engineering_review"
    else:
        status, claim = "contains_unstable_or_unresolved_points", "not_authorized"
    return {
        "points": points,
        "summary_table": [
            {
                "flow_rate_m3s": p["flow_rate_m3s"], "flow_rate_m3h": p["flow_rate_m3h"],
                "H_m": p["metrics"].get("H_m"), "eff_tt": p["metrics"].get("eff_tt"),
                "power_W": p["metrics"].get("power_W"), "convergence_status": p["convergence_status"],
            }
            for p in points
        ],
        "curve_status": status, "engineering_performance_claim": claim,
        "all_mechanically_valid": all(point["mechanical_ok"] for point in points),
        "note": "Each point uses the same mesh hash. Smoke or unstable points cannot be used as an engineering performance curve; stable points still require engineering review.",
    }


class PumpCurveService:
    def __init__(self, config: ServerConfig, jobs: JobService, artifacts: ArtifactStore, simerics: Any) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.simerics = simerics

    def submit_curve(
        self, source_spro: str, flows_m3s: list[float], *, iterations: int = 500,
        per_point_timeout_s: int = 1200, recent_window: int = 20,
    ) -> JobRecord:
        path = Path(source_spro).expanduser()
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".spro":
            raise SimericsRunError("source_spro must be an absolute existing .spro path")
        info = inspect_spro(path.resolve())
        if not info["mesh_ready"]:
            raise SimericsRunError(f"pump_curve_run requires a GUI-saved mesh-ready SPRO; got {info['mesh_state']}")
        flows = normalize_flows(flows_m3s)
        if not 1 <= iterations <= 2000:
            raise SimericsRunError("iterations must be between 1 and 2000")
        return self.simerics.launcher.submit("pump_curve_run", "experiments", {
            "source_spro": str(path.resolve()), "flows_m3s": flows, "iterations": int(iterations),
            "per_point_timeout_s": int(per_point_timeout_s), "recent_window": int(recent_window),
        })

    def _attach(self, job_id: str, path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            self.jobs.store.attach_artifact(job_id, self.artifacts.put_file(path, role))

    def execute_curve(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
        payload = job.payload
        source = Path(payload["source_spro"])
        flows = normalize_flows(list(payload["flows_m3s"]))
        iterations = int(payload["iterations"])
        per_point_timeout = float(payload.get("per_point_timeout_s", 1200))
        recent_window = int(payload.get("recent_window", 20))
        source_info = inspect_spro(source)
        if not source_info["mesh_ready"]:
            raise SimericsRunError(f"source SPRO is not mesh-ready: {source_info['mesh_state']}")
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        work = self.config.jobs_dir / job_id / "work"
        work.mkdir(parents=True, exist_ok=True)
        points: list[dict[str, Any]] = []
        mesh_hashes: set[str] = set()
        for index, flow in enumerate(flows, 1):
            self.jobs.store.update_job(
                job_id, stage=f"curve_point_{index}_of_{len(flows)}",
                progress=(index - 1) / len(flows),
                progress_message=f"Deriving and solving flow point {flow} m³/s ({index}/{len(flows)})",
                next_poll_ms=2000,
            )
            derived = self.simerics.set_operating_point(str(source), flow_rate_m3s=flow)
            derived_spro = Path(derived["case_spro"])
            mesh_hashes.add(derived["mesh_sgrd_sha256"])
            point_dir = work / f"point_{index:02d}"
            point_dir.mkdir(parents=True, exist_ok=True)
            dest = point_dir / derived_spro.name
            shutil.copyfile(derived_spro, dest)
            sgrd_src = Path(derived["case_sgrd"])
            shutil.copyfile(sgrd_src, point_dir / sgrd_src.name)
            stem = dest.stem
            out_path = point_dir / f"{stem}.out"
            integrals_path = point_dir / f"{stem}_integrals.txt"
            stderr_path = point_dir / "sim.stderr.log"
            stdout_path = point_dir / "sim.stdout.log"
            run_info = SimericsRunner(self.config.simerics_plus_exe).run(
                dest, iterations=iterations, timeout_s=per_point_timeout,
                stdout_path=stdout_path, stderr_path=stderr_path,
                on_tick=lambda elapsed, idx=index: self.jobs.store.update_job(
                    job_id, progress=(idx - 1 + 0.5) / len(flows),
                    progress_message=f"Solving flow point {idx}/{len(flows)}: elapsed {elapsed:.0f}s",
                ),
            )
            if not out_path.is_file() or not integrals_path.is_file():
                raise SimericsRunError(f"flow point {flow}: expected solver result files are missing")
            assessment = assess_run(out_path, integrals_path, stderr_path, iterations)
            for suffix, role in ((".out", "out"), ("_integrals.txt", "integrals.txt"), (".sres", "sres")):
                candidate = point_dir / f"{stem}{suffix}"
                self._attach(job_id, candidate, f"curve.point.{index:02d}.{role}")
            self._attach(job_id, stdout_path, f"curve.point.{index:02d}.stdout.log")
            self._attach(job_id, stderr_path, f"curve.point.{index:02d}.stderr.log")
            if not assessment["mechanical_ok"]:
                raise SimericsRunError(f"flow point {flow} failed integrity checks: " + "; ".join(assessment["issues"]))
            analysis = analyze_history(out_path, integrals_path, stderr_path, iterations, recent_window=recent_window)
            points.append({
                "flow_rate_m3s": flow, "flow_rate_m3h": round(flow * 3600.0, 10),
                "derived_id": derived["derived_id"], "derived_case_spro": derived["case_spro"],
                "mesh_sgrd_sha256": derived["mesh_sgrd_sha256"],
                "mechanical_ok": True, "iterations": analysis["iterations"],
                "convergence_status": analysis["convergence_status"],
                "engineering_performance_claim": analysis["engineering_performance_claim"],
                "stability_ok": analysis["stability_ok"], "mass_balance_ok": analysis["mass_balance_ok"],
                "metrics": assessment["metrics_last"], "quality_flags": analysis["quality_flags"],
                "stability": {key: {"relative_std_percent": value.get("relative_std_percent"), "std": value.get("std")} for key, value in analysis["stability"].items()},
                "residuals_last": analysis["residuals_last"], "warnings": analysis["warnings"],
                "runner_duration_ms": run_info["duration_ms"], "cells": assessment["cells"], "faces": assessment["faces"],
                "output_files": {"out": str(out_path), "integrals": str(integrals_path), "sres": str(point_dir / f"{stem}.sres")},
            })
            (work / "curve_checkpoint.json").write_text(json.dumps({"completed_points": points}, ensure_ascii=False, indent=2), encoding="utf-8")
            self.jobs.store.update_job(job_id, progress=index / len(flows),
                                        progress_message=f"Flow point {index}/{len(flows)} mechanically valid: {flow} m³/s",
                                        next_poll_ms=1000)
        if len(mesh_hashes) != 1:
            raise SimericsRunError("curve points did not reuse one identical mesh hash")
        summary = build_curve_summary(points)
        summary.update({
            "source_spro": str(source), "source_sgrd_sha256": next(iter(mesh_hashes)),
            "requested_iterations": iterations, "point_count": len(points),
            "recent_window": recent_window,
        })
        self._attach(job_id, work / "curve_checkpoint.json", "curve.completed.json")
        return summary
