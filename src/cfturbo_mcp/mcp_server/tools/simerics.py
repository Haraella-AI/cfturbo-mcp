"""Minimal Simerics loop tools: inspect, GUI mesh, background run, results."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError


def _submitted(job: Any) -> dict[str, Any]:
    return {"job_id": job.id, "state": job.state.value, "operation": job.operation,
            "resource": job.resource, "status_tool": "job_get", "next_poll_ms": 1000}


def register_simerics_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(name="sim_inspect_case", description="Inspect a Simerics SPRO read-only. Reports whether it is a fresh CFturbo export needing GUI first mesh, or a GUI-saved mesh-ready include-SPRO with SGrd, plus imported STL status and design expressions.")
    def sim_inspect_case(source_spro: Annotated[str, Field(description="Absolute path to a .spro file")]) -> dict[str, Any]:
        try:
            return runtime.simerics.inspect_case(source_spro)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_mesh", description="Submit an asynchronous first-mesh job. Opens the user-visible SimericsMP+ GUI on an isolated fresh CFturbo export, waits for automatic volume meshing, sends Ctrl+S, verifies the GUI-rewritten include-SPRO and SGrd, then closes the GUI. Do not run fresh exports with headless autorun (known MGI defect). Returns job_id immediately; poll job_get.")
    def sim_mesh(
        source_spro: Annotated[str, Field(description="Absolute path to fresh exported .spro with adjacent STL files")],
        timeout_s: Annotated[int, Field(ge=30, le=1800, description="Maximum GUI mesh wall time")] = 900,
    ) -> dict[str, Any]:
        try:
            return _submitted(runtime.simerics.submit_mesh(source_spro, timeout_s=timeout_s))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_run", description="Execute SimericsMP+.exe background solve for a GUI-saved mesh-ready SPRO. Isolates SPRO+SGrd, sets exactly the requested iteration limit and optionally save_result_interval (unspecified fields stay unchanged), runs -run, and returns mechanical integrity facts plus raw metrics/residuals. No convergence or engineering-quality verdict is produced.")
    def sim_run(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready .spro (result of sim_mesh)")],
        iterations: Annotated[int, Field(ge=1, le=2000, description="Requested steady iterations; 500 is full default export, 10 is a smoke test")] = 500,
        save_result_interval: Annotated[int | None, Field(ge=1, le=100000, description="Optional explicit save-result interval; if omitted the existing SPRO value is left unchanged")] = None,
        timeout_s: Annotated[int, Field(ge=10, le=3600, description="Maximum background solver wall time")] = 1200,
    ) -> dict[str, Any]:
        try:
            return _submitted(runtime.simerics.submit_run(source_spro, iterations=iterations, save_result_interval=save_result_interval, timeout_s=timeout_s))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_continue", description="Execute an explicit continuation of a succeeded sim_run/sim_continue job. Copies parent final SPRO+SGrd+.sres to a new isolated directory, translates the requested total_iterations into the additional stage iteration count, and changes save_result_interval only when explicitly supplied. Checks first output iteration=parent_last+1 and returns mechanical facts/raw measurements; no continuation or acceptance decision beyond this requested action.")
    def sim_continue(
        parent_job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$", description="Succeeded sim_run or sim_continue job to extend")],
        total_iterations: Annotated[int, Field(ge=2, le=20000, description="New total iteration limit, greater than both parent last iteration and previous requested limit")],
        save_result_interval: Annotated[int | None, Field(ge=1, le=100000, description="Optional explicit save-result interval; omitted keeps the parent SPRO value unchanged")] = None,
        timeout_s: Annotated[int, Field(ge=10, le=3600, description="Maximum wall time for this continuation stage")] = 1200,
    ) -> dict[str, Any]:
        try:
            return _submitted(runtime.simerics.submit_continue(parent_job_id, total_iterations=total_iterations, timeout_s=timeout_s, save_result_interval=save_result_interval))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_get_results", description="Read stored raw results/measurements from a terminal Simerics mesh, run, continuation, or experiment job. Does not supply convergence verdicts, authorization labels, or recommended next actions.")
    def sim_get_results(job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$")]) -> dict[str, Any]:
        try:
            return runtime.simerics.get_results(job_id)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_set_operating_point", description="Create an isolated derived case from a GUI-saved mesh-ready SPRO by editing only whitelisted CFturbo operating-point expressions (flow, inlet total pressure, rotational speed). Copies SPRO+SGrd, never mutates the source, and reuses the existing mesh. Returns the derived case_spro for sim_run.")
    def sim_set_operating_point(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        flow_rate_m3s: Annotated[float | None, Field(gt=0, description="Outlet volumetric flow in m³/s")] = None,
        flow_rate_m3h: Annotated[float | None, Field(gt=0, description="Outlet volumetric flow in m³/h; alias of flow_rate_m3s, do not send both")] = None,
        inlet_total_pressure_pa: Annotated[float | None, Field(gt=0, description="Inlet total pressure in Pa")] = None,
        rotational_speed_rpm: Annotated[float | None, Field(gt=0, description="Impeller rotational speed in rpm")] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.set_operating_point(
                source_spro, flow_rate_m3s=flow_rate_m3s, flow_rate_m3h=flow_rate_m3h,
                inlet_total_pressure_pa=inlet_total_pressure_pa,
                rotational_speed_rpm=rotational_speed_rpm,
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_prepare_case", description="Prepare an immutable isolated case snapshot and return structural facts only. For a mesh-ready SPRO copies SPRO+SGrd to <stateDir>/cases; for a fresh export copies SPRO+all referenced STLs+SDSP. Returns mesh_ready, file paths/hashes/counts; it does not prescribe a next tool.")
    def sim_prepare_case(
        source_spro: Annotated[str, Field(description="Absolute path to an exported or GUI-saved .spro")],
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.prepare_case(source_spro)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_set_solver", description="Create an isolated derived case on the same GUI mesh with whitelisted solver-setting changes only: flow velocity/pressure relaxation (0..1), flow numeric schemes (upwind or 2ndorderupwind), cavitation model (const_gas_mass_frac or var_gas_mass_frac). Source SPRO/SGrd unchanged; returns written and verified settings. Setting changes are not automatically proof of better convergence.")
    def sim_set_solver(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        flow_relaxation_velocity: Annotated[float | None, Field(ge=0, le=1, description="Flow velocity relaxation factor; 0 retains Simerics auto/default behavior")] = None,
        flow_relaxation_pressure: Annotated[float | None, Field(ge=0, le=1, description="Flow pressure relaxation factor; 0 retains Simerics auto/default behavior")] = None,
        flow_numeric_velocity: Annotated[Literal["upwind", "2ndorderupwind"] | None, Field(description="Flow velocity convection scheme")] = None,
        flow_numeric_pressure: Annotated[Literal["upwind", "2ndorderupwind"] | None, Field(description="Flow pressure scheme")] = None,
        cavitation_model: Annotated[Literal["const_gas_mass_frac", "var_gas_mass_frac"] | None, Field(description="Cavitation model")] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.set_solver(
                source_spro, flow_relaxation_velocity=flow_relaxation_velocity,
                flow_relaxation_pressure=flow_relaxation_pressure,
                flow_numeric_velocity=flow_numeric_velocity, flow_numeric_pressure=flow_numeric_pressure,
                cavitation_model=cavitation_model,
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_analyze", description="Deterministically compute raw history statistics for a succeeded sim_run/sim_continue job: optional explicitly supplied ordered history_job_ids merge stages by real iteration number; returns tail mean/sample std/relative std/min/max, mass imbalances, residuals, mechanical continuity facts. It does not choose history automatically and does not decide convergence or engineering suitability.")
    def sim_analyze(
        job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$")],
        recent_window: Annotated[int, Field(ge=2, le=500, description="Number of final iterations used for stability statistics")] = 20,
        history_job_ids: Annotated[list[str] | None, Field(description="Optional explicit root-to-latest ordered job ids to merge; must end with job_id. If omitted, analyzes only job_id stage.")] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.analyze_run(job_id, recent_window=recent_window, history_job_ids=history_job_ids)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
