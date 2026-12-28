"""Simerics result queries and explicit history analysis."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cfturbo_mcp.modules.jobs.models import JobRecord
from cfturbo_mcp.modules.jobs.ports import JobRuntimePort
from cfturbo_mcp.modules.simerics.common import _absolute_result_file
from cfturbo_mcp.modules.simerics.ports import ResultAnalysisPort
from cfturbo_mcp.shared.errors import SimericsRunError


class SimericsResultService:
    def __init__(
        self,
        jobs: JobRuntimePort,
        platform: ResultAnalysisPort,
    ) -> None:
        self.jobs = jobs
        self.platform = platform

    def analyze_run(
        self,
        job_id: str,
        *,
        recent_window: int = 20,
        history_job_ids: list[str] | None = None,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        self.jobs.recover_stale_jobs(job_id=job_id)
        job = self.jobs.require_job(job_id)
        if job.operation not in {"sim_run", "sim_continue"}:
            raise SimericsRunError(f"sim_analyze requires a sim_run/sim_continue job, got {job.operation}")
        if job.state.value != "succeeded" or not isinstance(job.result, dict):
            raise SimericsRunError(f"sim_run job {job_id} is not succeeded; state={job.state.value}")
        chain: list[JobRecord] = []
        if history_job_ids is None:
            chain = [job]
        else:
            if not history_job_ids:
                raise SimericsRunError("history_job_ids must be non-empty when supplied")
            if history_job_ids[-1] != job_id:
                raise SimericsRunError("history_job_ids is ordered root-to-latest and must end with job_id")
            if len(history_job_ids) > 256 or len(set(history_job_ids)) != len(history_job_ids):
                raise SimericsRunError("history_job_ids must contain at most 256 distinct job ids")
            previous: JobRecord | None = None
            for history_id in history_job_ids:
                stage = self.jobs.require_job(history_id)
                if stage.operation not in {"sim_run", "sim_continue"}:
                    raise SimericsRunError(f"history stage {history_id} is not a sim_run/sim_continue job")
                if stage.state.value != "succeeded" or not isinstance(stage.result, dict):
                    raise SimericsRunError(f"history stage {history_id} is not a succeeded simulation")
                if previous is None:
                    if stage.operation != "sim_run":
                        raise SimericsRunError("history_job_ids must begin with the root sim_run job")
                else:
                    if stage.operation != "sim_continue":
                        raise SimericsRunError(f"history stage {history_id} must be a sim_continue job")
                    if stage.parent_job_id != previous.id:
                        raise SimericsRunError(f"history stage {history_id} does not continue {previous.id}")
                    if stage.payload.get("parent_job_id") not in {None, previous.id}:
                        raise SimericsRunError(f"history stage {history_id} payload has a different parent")
                    if not isinstance(previous.result, dict):
                        raise SimericsRunError(f"history stage {previous.id} has no result mapping")
                    previous_last = previous.result.get("last_iteration")
                    if previous_last is not None and stage.result.get("restart_from_iteration") != previous_last:
                        raise SimericsRunError(
                            f"history stage {history_id} does not restart from iteration {previous_last}"
                        )
                chain.append(stage)
                previous = stage
        stage_results: list[dict[str, Any]] = []
        for stage in chain:
            assert isinstance(stage.result, dict)
            stage_results.append(
                {
                    **stage.result,
                    "job_id": stage.id,
                    "operation": stage.operation,
                }
            )
        try:
            report = self.platform.analyze_history_chain(stage_results, recent_window=recent_window)
        except (OSError, ValueError) as exc:
            raise SimericsRunError(f"cannot analyze Simerics history: {exc}") from exc
        report["job_id"] = job_id
        report["history_job_ids"] = [stage.id for stage in chain]
        report["history_selection"] = "explicit" if history_job_ids is not None else "single_job_only"
        report["provenance"] = job.result.get("provenance")
        try:
            report["series"] = self.platform.build_bounded_history(
                stage_results,
                first_n=first_n,
                last_n=last_n,
                iteration_start=iteration_start,
                iteration_end=iteration_end,
                max_rows=max_rows,
            )
        except (OSError, ValueError) as exc:
            report["series"] = {"available": False, "reason": str(exc), "rows": [], "sources": []}
        return report

    def get_results(
        self,
        job_id: str,
        *,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        self.jobs.recover_stale_jobs(job_id=job_id)
        job = self.jobs.require_job(job_id)
        if job.operation not in {"sim_mesh", "sim_run", "sim_continue", "pump_curve_run", "pump_npsh_run"}:
            raise SimericsRunError(f"job {job_id} is not a Simerics mesh/run/experiment job")
        data: dict[str, Any] = {
            "job_id": job.id,
            "operation": job.operation,
            "state": job.state.value,
            "available": job.state.value == "succeeded" and job.result is not None,
        }
        if job.result is not None:
            data.update(job.result)
        if job.error_code:
            data.update({"error_code": job.error_code, "error_message": job.error_message})
        requested_slice = bool(first_n or last_n or iteration_start is not None or iteration_end is not None)
        if requested_slice:
            if job.operation not in {"sim_run", "sim_continue"} or not isinstance(job.result, dict):
                data["series"] = {
                    "available": False,
                    "reason": "series slices are available for succeeded sim_run/sim_continue jobs only",
                    "rows": [],
                    "sources": [],
                }
            else:
                try:
                    data["series"] = self.platform.build_bounded_history(
                        [{**job.result, "job_id": job.id}],
                        first_n=first_n,
                        last_n=last_n,
                        iteration_start=iteration_start,
                        iteration_end=iteration_end,
                        max_rows=max_rows,
                    )
                except (OSError, ValueError) as exc:
                    data["series"] = {
                        "available": False,
                        "reason": str(exc),
                        "rows": [],
                        "sources": [],
                    }
        return data

    def inspect_results(
        self,
        result_path: str,
        *,
        integrals_path: str | None = None,
        stderr_path: str | None = None,
        requested_iterations: int | None = None,
        recent_window: int = 20,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        """Inspect existing Simerics outputs by path; no job or mutation required."""
        out_path = _absolute_result_file(result_path, "result_path")
        if out_path.suffix.lower() != ".out":
            raise SimericsRunError("result_path must point to a Simerics .out file")
        if integrals_path is not None:
            integrals_file: Path | None = _absolute_result_file(integrals_path, "integrals_path")
        else:
            candidate = out_path.with_name(f"{out_path.stem}_integrals.txt")
            integrals_file = candidate if candidate.is_file() else None
        if stderr_path is not None:
            stderr_file: Path | None = _absolute_result_file(stderr_path, "stderr_path")
        else:
            stderr_file = None
            for candidate in (
                out_path.parent / "sim.stderr.log",
                out_path.with_name(out_path.stem + ".stderr.log"),
            ):
                if candidate.is_file():
                    stderr_file = candidate.resolve()
                    break
        try:
            report = self.platform.inspect_result_files(
                out_path,
                integrals_path=integrals_file,
                stderr_path=stderr_file,
                requested_iterations=requested_iterations,
                recent_window=recent_window,
            )
        except (OSError, ValueError) as exc:
            raise SimericsRunError(f"cannot inspect Simerics result files: {exc}") from exc
        sres_path = out_path.with_suffix(".sres")
        report["companion_files"] = {
            "sres": {
                "path": str(sres_path),
                "exists": sres_path.is_file(),
                "bytes": sres_path.stat().st_size if sres_path.is_file() else None,
            }
        }
        if integrals_file is None:
            report["series"] = {
                "available": False,
                "reason": "series require the integrals table",
                "rows": [],
                "sources": [],
            }
        else:
            try:
                report["series"] = self.platform.build_bounded_history(
                    [
                        {
                            "source_id": "path",
                            "outputs": {
                                "out": str(out_path),
                                "integrals": str(integrals_file),
                                "stderr": str(stderr_file) if stderr_file is not None else None,
                            },
                        }
                    ],
                    first_n=first_n,
                    last_n=last_n,
                    iteration_start=iteration_start,
                    iteration_end=iteration_end,
                    max_rows=max_rows,
                )
            except (OSError, ValueError) as exc:
                report["series"] = {
                    "available": False,
                    "reason": str(exc),
                    "rows": [],
                    "sources": [],
                }
        return report
