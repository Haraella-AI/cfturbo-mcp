"""Minimal Simerics loop tools: inspect, GUI mesh, background run, results."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, StringConstraints

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError
from cfturbo_mcp.domain.presentation import strip_legacy_model_verdicts

JobId = Annotated[str, StringConstraints(pattern=r"^job_[0-9a-f]{16}$")]


def _submitted(job: Any) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "state": job.state.value,
        "operation": job.operation,
        "resource": job.resource,
        "status_tool": "job_get",
        "next_poll_ms": 1000,
    }


def register_simerics_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="sim_inspect_case",
        description=(
            "Inspect a Simerics SPRO read-only. Reports whether it is a fresh CFturbo export needing "
            "GUI first mesh, or a GUI-saved mesh-ready include-SPRO with SGrd, plus imported STL "
            "status, mesh binding state and design expressions. manual_guidance only describes "
            "GUI-only software steps that are intentionally not automated."
        ),
    )
    def sim_inspect_case(
        source_spro: Annotated[str, Field(description="Absolute path to a .spro file")],
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.inspect_case(source_spro)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_adopt_gui_mesh",
        description=(
            "Validate and register a user-built Simerics GUI mesh without launching or controlling "
            "the GUI. saved_spro must already be saved by the user and contain exactly one existing "
            "SGrd include. The tool verifies the original export/geometry provenance, copies "
            "SPRO+SGrd to an isolated case, fixes hashes and writes the mesh-binding manifest used "
            "by sim_run. It never focuses, restores, clicks or types into a window and makes no "
            "engineering-quality verdict. Requires either the baseline created by sim_prepare_case "
            "(with its STL files kept) or a pristine reference_spro."
        ),
    )
    def sim_adopt_gui_mesh(
        saved_spro: Annotated[
            str,
            Field(
                description="Absolute path to the SPRO the user manually saved after building the mesh in Simerics GUI"
            ),
        ],
        reference_spro: Annotated[
            str | None,
            Field(
                description=(
                    "Optional pristine fresh-export SPRO with STL files; required only when the "
                    "sim_prepare_case baseline is absent"
                )
            ),
        ] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.adopt_gui_mesh(saved_spro, reference_spro=reference_spro)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_run",
        description=(
            "Submit an asynchronous SimericsMP+.exe background solve for a GUI-saved, mesh-bound "
            "SPRO (adopted with sim_adopt_gui_mesh). Isolates pinned SPRO+SGrd inputs, sets "
            "exactly the requested iteration limit and "
            "optionally save_result_interval (unspecified fields stay unchanged), and runs -run. "
            "This call returns only a submission acknowledgement; poll job_get, then call "
            "sim_get_results for mechanical facts, raw metrics and residuals. No convergence or "
            "engineering-quality verdict is produced."
        ),
    )
    def sim_run(
        source_spro: Annotated[
            str,
            Field(
                description=(
                    "Absolute path to a GUI-saved mesh-ready .spro with a valid mesh binding "
                    "(for example the case_spro returned by sim_adopt_gui_mesh)"
                )
            ),
        ],
        iterations: Annotated[
            int,
            Field(
                ge=1, le=2000, description="Requested steady iterations; 500 is full default export, 10 is a smoke test"
            ),
        ] = 500,
        save_result_interval: Annotated[
            int | None,
            Field(
                ge=1,
                le=100000,
                description=(
                    "Optional explicit save-result interval; if omitted the existing SPRO value is left unchanged"
                ),
            ),
        ] = None,
        timeout_s: Annotated[int, Field(ge=10, le=3600, description="Maximum background solver wall time")] = 1200,
    ) -> dict[str, Any]:
        try:
            return _submitted(
                runtime.simerics.submit_run(
                    source_spro, iterations=iterations, save_result_interval=save_result_interval, timeout_s=timeout_s
                )
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_continue",
        description=(
            "Submit an asynchronous, explicit continuation of a succeeded sim_run/sim_continue job. "
            "Snapshots parent final SPRO+SGrd+.sres into a new directory, translates total_iterations "
            "into the additional stage iteration count, and changes save_result_interval only when "
            "supplied. This call returns only a submission acknowledgement; poll job_get, then use "
            "sim_get_results for mechanical facts/raw measurements. No automatic continuation or "
            "acceptance decision is made."
        ),
    )
    def sim_continue(
        parent_job_id: Annotated[
            str, Field(pattern=r"^job_[0-9a-f]{16}$", description="Succeeded sim_run or sim_continue job to extend")
        ],
        total_iterations: Annotated[
            int,
            Field(
                ge=2,
                le=20000,
                description=(
                    "New total iteration limit, greater than both parent last iteration and previous requested limit"
                ),
            ),
        ],
        save_result_interval: Annotated[
            int | None,
            Field(
                ge=1,
                le=100000,
                description="Optional explicit save-result interval; omitted keeps the parent SPRO value unchanged",
            ),
        ] = None,
        timeout_s: Annotated[
            int, Field(ge=10, le=3600, description="Maximum wall time for this continuation stage")
        ] = 1200,
    ) -> dict[str, Any]:
        try:
            return _submitted(
                runtime.simerics.submit_continue(
                    parent_job_id,
                    total_iterations=total_iterations,
                    timeout_s=timeout_s,
                    save_result_interval=save_result_interval,
                )
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_get_results",
        description=(
            "Read stored raw results/measurements from a terminal Simerics mesh, run, continuation, "
            "or experiment job. Does not supply convergence verdicts, authorization labels, or "
            "recommended next actions. Optionally request bounded raw iteration slices for a "
            "succeeded sim_run/sim_continue job: first_n, last_n and/or inclusive iteration range; "
            "rows include metrics, residuals, iteration and source_id with bounded log diagnostics. "
            "No selector keeps the original summary-only response."
        ),
    )
    def sim_get_results(
        job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$")],
        first_n: Annotated[int, Field(ge=0, le=500, description="Optional first N merged rows")] = 0,
        last_n: Annotated[int, Field(ge=0, le=500, description="Optional last N merged rows")] = 0,
        iteration_start: Annotated[
            int | None, Field(ge=1, description="Optional inclusive first iteration number")
        ] = None,
        iteration_end: Annotated[
            int | None, Field(ge=1, description="Optional inclusive last iteration number")
        ] = None,
        max_rows: Annotated[int, Field(ge=1, le=500, description="Hard cap on returned series rows")] = 100,
    ) -> dict[str, Any]:
        try:
            return strip_legacy_model_verdicts(
                runtime.simerics.get_results(
                    job_id,
                    first_n=first_n,
                    last_n=last_n,
                    iteration_start=iteration_start,
                    iteration_end=iteration_end,
                    max_rows=max_rows,
                )
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_inspect_results",
        description=(
            "Read-only inspection of existing Simerics result files by path, with no job record "
            "required. Parses result_path (.out) plus companion <stem>_integrals.txt and available "
            "sim.stderr.log. Returns iteration facts, completion marker, raw last metrics/residuals, "
            "mass imbalances, bounded warnings/errors/stderr, optional tail statistics and explicit "
            "mechanical consistency issues. Optional requested_iterations enables the limit "
            "comparison; optional explicit companion paths override discovery. Never runs or edits "
            "the solver and produces no engineering-quality verdict. Optional first_n, last_n "
            "and/or iteration_start/end request bounded raw per-iteration metrics/residuals with "
            "source file diagnostics; max_rows caps the response."
        ),
    )
    def sim_inspect_results(
        result_path: Annotated[str, Field(description="Absolute path to an existing Simerics .out result file")],
        integrals_path: Annotated[
            str | None,
            Field(
                description=(
                    "Optional explicit absolute path to the integrals table; default is "
                    "<result stem>_integrals.txt beside result_path"
                )
            ),
        ] = None,
        stderr_path: Annotated[
            str | None,
            Field(
                description=(
                    "Optional explicit absolute path to solver stderr; default checks sim.stderr.log "
                    "and <stem>.stderr.log beside result_path"
                )
            ),
        ] = None,
        requested_iterations: Annotated[
            int | None,
            Field(
                ge=1,
                description=(
                    "Optional known requested iteration limit for a factual comparison; "
                    "otherwise stopped_before_limit is null"
                ),
            ),
        ] = None,
        recent_window: Annotated[
            int, Field(ge=2, le=500, description="Trailing iterations for deterministic statistics")
        ] = 20,
        first_n: Annotated[int, Field(ge=0, le=500, description="Optional first N rows")] = 0,
        last_n: Annotated[int, Field(ge=0, le=500, description="Optional last N rows")] = 0,
        iteration_start: Annotated[
            int | None, Field(ge=1, description="Optional inclusive first iteration number")
        ] = None,
        iteration_end: Annotated[
            int | None, Field(ge=1, description="Optional inclusive last iteration number")
        ] = None,
        max_rows: Annotated[int, Field(ge=1, le=500, description="Hard cap on returned series rows")] = 100,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.inspect_results(
                result_path,
                integrals_path=integrals_path,
                stderr_path=stderr_path,
                requested_iterations=requested_iterations,
                recent_window=recent_window,
                first_n=first_n,
                last_n=last_n,
                iteration_start=iteration_start,
                iteration_end=iteration_end,
                max_rows=max_rows,
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_set_operating_point",
        description=(
            "Create an isolated bound derived case from a GUI-saved mesh-ready SPRO by editing only "
            "whitelisted CFturbo operating-point expressions (flow, inlet total pressure, rotational "
            "speed). Copies SPRO+SGrd+manifest, never mutates the source, and reuses the existing "
            "mesh. Returns the derived case_spro for sim_run."
        ),
    )
    def sim_set_operating_point(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        flow_rate_m3s: Annotated[float | None, Field(gt=0, description="Outlet volumetric flow in m³/s")] = None,
        flow_rate_m3h: Annotated[
            float | None,
            Field(gt=0, description="Outlet volumetric flow in m³/h; alias of flow_rate_m3s, do not send both"),
        ] = None,
        inlet_total_pressure_pa: Annotated[float | None, Field(gt=0, description="Inlet total pressure in Pa")] = None,
        rotational_speed_rpm: Annotated[
            float | None, Field(gt=0, description="Impeller rotational speed in rpm")
        ] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.set_operating_point(
                source_spro,
                flow_rate_m3s=flow_rate_m3s,
                flow_rate_m3h=flow_rate_m3h,
                inlet_total_pressure_pa=inlet_total_pressure_pa,
                rotational_speed_rpm=rotational_speed_rpm,
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_prepare_case",
        description=(
            "Prepare an immutable isolated case snapshot and return structural facts only. For a "
            "mesh-ready SPRO copies SPRO+SGrd+manifest to <stateDir>/cases; for a fresh export "
            "copies SPRO+all referenced STLs+SDSP. Returns mesh_ready, mesh_bound, file paths/hashes; "
            "it does not prescribe a next tool."
        ),
    )
    def sim_prepare_case(
        source_spro: Annotated[str, Field(description="Absolute path to an exported or GUI-saved .spro")],
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.prepare_case(source_spro)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_set_solver",
        description=(
            "Create an isolated bound derived case on the same GUI mesh with whitelisted "
            "solver-setting changes only: flow velocity/pressure relaxation (0..1), flow numeric "
            "schemes (upwind or 2ndorderupwind), cavitation model (const_gas_mass_frac or "
            "var_gas_mass_frac). Source SPRO/SGrd unchanged; returns written and verified settings. "
            "Setting changes are not automatically proof of better convergence."
        ),
    )
    def sim_set_solver(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        flow_relaxation_velocity: Annotated[
            float | None,
            Field(ge=0, le=1, description="Flow velocity relaxation factor; 0 retains Simerics auto/default behavior"),
        ] = None,
        flow_relaxation_pressure: Annotated[
            float | None,
            Field(ge=0, le=1, description="Flow pressure relaxation factor; 0 retains Simerics auto/default behavior"),
        ] = None,
        flow_numeric_velocity: Annotated[
            Literal["upwind", "2ndorderupwind"] | None, Field(description="Flow velocity convection scheme")
        ] = None,
        flow_numeric_pressure: Annotated[
            Literal["upwind", "2ndorderupwind"] | None, Field(description="Flow pressure scheme")
        ] = None,
        cavitation_model: Annotated[
            Literal["const_gas_mass_frac", "var_gas_mass_frac"] | None, Field(description="Cavitation model")
        ] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.set_solver(
                source_spro,
                flow_relaxation_velocity=flow_relaxation_velocity,
                flow_relaxation_pressure=flow_relaxation_pressure,
                flow_numeric_velocity=flow_numeric_velocity,
                flow_numeric_pressure=flow_numeric_pressure,
                cavitation_model=cavitation_model,
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="sim_analyze",
        description=(
            "Deterministically compute raw history statistics for a succeeded sim_run/sim_continue "
            "job. Explicitly supplied history_job_ids must be a real parent-linked chain ending at "
            "job_id; stages are merged by iteration number. Returns tail mean/sample std/relative "
            "std/min/max, mass imbalances, residuals and mechanical continuity facts. It does not "
            "choose history automatically and does not decide convergence or engineering suitability. "
            "Optional first_n, last_n and/or inclusive iteration range return bounded raw rows "
            "with metrics, residuals, iteration and source_id plus per-source log diagnostics."
        ),
    )
    def sim_analyze(
        job_id: Annotated[str, Field(pattern=r"^job_[0-9a-f]{16}$")],
        recent_window: Annotated[
            int, Field(ge=2, le=500, description="Number of final iterations used for stability statistics")
        ] = 20,
        history_job_ids: Annotated[
            list[JobId] | None,
            Field(
                max_length=256,
                description=(
                    "Optional explicit root-to-latest job ids to merge; must be a real "
                    "sim_run→sim_continue parent chain ending with job_id. If omitted, analyzes "
                    "only the job_id stage."
                ),
            ),
        ] = None,
        first_n: Annotated[int, Field(ge=0, le=500, description="Optional first N merged rows")] = 0,
        last_n: Annotated[int, Field(ge=0, le=500, description="Optional last N merged rows")] = 0,
        iteration_start: Annotated[
            int | None, Field(ge=1, description="Optional inclusive first iteration number")
        ] = None,
        iteration_end: Annotated[
            int | None, Field(ge=1, description="Optional inclusive last iteration number")
        ] = None,
        max_rows: Annotated[int, Field(ge=1, le=500, description="Hard cap on returned series rows")] = 100,
    ) -> dict[str, Any]:
        try:
            return runtime.simerics.analyze_run(
                job_id,
                recent_window=recent_window,
                history_job_ids=history_job_ids,
                first_n=first_n,
                last_n=last_n,
                iteration_start=iteration_start,
                iteration_end=iteration_end,
                max_rows=max_rows,
            )
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
