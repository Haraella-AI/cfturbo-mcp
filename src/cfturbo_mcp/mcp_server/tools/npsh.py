"""NPSH screening experiment tool."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError


def register_npsh_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="pump_npsh_run",
        description=(
            "Submit exactly the model-supplied fixed-mesh NPSHa pressure points, run once each. "
            "For each point it sets inlet absolute total pressure to pt_in=p_vap+NPSHa*rho*g (and "
            "rewrites vflow_out only when the optional flow_rate_m3s override is supplied). "
            "This call returns only a submission acknowledgement; poll job_get, then call "
            "sim_get_results for raw H/Eff/power/stability statistics. It chooses no reference, "
            "continuation policy, threshold, NPSH3 bracket or verdict; an explicit reference_npsha_m "
            "only adds arithmetic head_drop_fraction."
        ),
    )
    def pump_npsh_run(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        npsha_values_m: Annotated[
            list[float],
            Field(
                min_length=1,
                max_length=16,
                description="Distinct positive NPSHa values in metres, evaluated high to low",
            ),
        ],
        iterations: Annotated[
            int,
            Field(ge=1, le=2000, description="Initial iterations per point; 10 is smoke, 500 is engineering-oriented"),
        ] = 500,
        per_point_timeout_s: Annotated[int, Field(ge=10, le=3600, description="Wall timeout per solve stage")] = 1200,
        recent_window: Annotated[
            int, Field(ge=2, le=500, description="Trailing iterations for stability statistics")
        ] = 20,
        save_result_interval: Annotated[
            int | None,
            Field(
                ge=1,
                le=100000,
                description=(
                    "Optional explicit save-result interval per point; omitted preserves the derived SPRO value"
                ),
            ),
        ] = None,
        flow_rate_m3s: Annotated[
            float | None, Field(gt=0, description="Optional fixed flow override; default uses SPRO vflow_out")
        ] = None,
        reference_npsha_m: Annotated[
            float | None,
            Field(
                gt=0,
                description=(
                    "Optional model-selected reference point, must be one of npsha_values_m; "
                    "only then compute head_drop_fraction"
                ),
            ),
        ] = None,
    ) -> dict[str, Any]:
        try:
            job = runtime.npsh.submit_npsh(
                source_spro,
                npsha_values_m,
                iterations=iterations,
                per_point_timeout_s=per_point_timeout_s,
                recent_window=recent_window,
                save_result_interval=save_result_interval,
                flow_rate_m3s=flow_rate_m3s,
                reference_npsha_m=reference_npsha_m,
            )
            return {
                "job_id": job.id,
                "state": job.state.value,
                "operation": job.operation,
                "resource": job.resource,
                "status_tool": "job_get",
                "next_poll_ms": 2000,
            }
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
