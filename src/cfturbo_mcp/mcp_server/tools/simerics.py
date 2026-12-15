"""Minimal Simerics loop tools: inspect, GUI mesh, background run, results."""

from __future__ import annotations

from typing import Annotated, Any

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

    @server.tool(name="sim_run", description="Submit SimericsMP+.exe background solve for a GUI-saved mesh-ready SPRO. Isolates only SPRO+SGrd, sets requested iterations/save interval, runs -run, then validates completion marker, empty stderr, iteration/table counts and parses residuals+userdef metrics. Results include convergence_status; small iteration counts are smoke tests, not engineering performance approval.")
    def sim_run(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready .spro (result of sim_mesh)")],
        iterations: Annotated[int, Field(ge=1, le=2000, description="Requested steady iterations; 500 is full default export, 10 is a smoke test")] = 500,
        timeout_s: Annotated[int, Field(ge=10, le=3600, description="Maximum background solver wall time")] = 1200,
    ) -> dict[str, Any]:
        try:
            return _submitted(runtime.simerics.submit_run(source_spro, iterations=iterations, timeout_s=timeout_s))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_continue", description="Submit an asynchronous continuation of a succeeded sim_run/sim_continue job. Copies the parent's final SPRO, SGrd and .sres to a new isolated run directory, raises only the total iteration limit, checks the first output iteration is parent_last+1, empty stderr and parsed results. Requires total_iterations greater than the parent's previous requested limit. Does not authorize engineering claims by itself.")
    def sim_continue(
        parent_job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$", description="Succeeded sim_run or sim_continue job to extend")],
        total_iterations: Annotated[int, Field(ge=2, le=20000, description="New total iteration limit, greater than both parent last iteration and previous requested limit")],
        timeout_s: Annotated[int, Field(ge=10, le=3600, description="Maximum wall time for this continuation stage")] = 1200,
    ) -> dict[str, Any]:
        try:
            return _submitted(runtime.simerics.submit_continue(parent_job_id, total_iterations=total_iterations, timeout_s=timeout_s))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(name="sim_get_results", description="Read parsed metrics/residuals and convergence flags from a terminal sim_run/sim_continue job, mesh provenance from sim_mesh, or a multi-point curve result from pump_curve_run. Engineering performance claims are not authorized for smoke or unverified runs.")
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

    @server.tool(name="sim_analyze", description="Analyze a succeeded sim_run/sim_continue job's real history: tail mean/std/min/max of head, efficiency, torque and power; residual endpoints; mass balance and convergence status. By default follows parent_job_id and merges all root+continuation stages by actual iteration numbers, reporting history_job_ids and per-stage summaries. Smoke runs remain unauthorized; stable early-stop is a review candidate, not automatic engineering certification.")
    def sim_analyze(
        job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$")],
        recent_window: Annotated[int, Field(ge=2, le=500, description="Number of final iterations used for stability statistics")] = 20,
        include_parents: Annotated[bool, Field(description="Follow and merge succeeded parent solve/continuation stages; false analyzes only this job stage")] = True,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.analyze_run(job_id, recent_window=recent_window, include_parents=include_parents)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
