"""Simerics run and continuation MCP tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from cfturbo_mcp.mcp_server.responses import submitted_job, tool_error
from cfturbo_mcp.mcp_server.runtime import Runtime
from cfturbo_mcp.modules.simerics.limits import MAX_RUN_ITERATIONS, MAX_TOTAL_ITERATIONS
from cfturbo_mcp.shared.errors import CftError


def register_simerics_run_tools(server: MCPServer, runtime: Runtime) -> None:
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
                ge=1,
                le=MAX_RUN_ITERATIONS,
                description="Requested steady iterations; 500 is full default export, 10 is a smoke test",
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
            return submitted_job(
                runtime.simerics.submit_run(
                    source_spro, iterations=iterations, save_result_interval=save_result_interval, timeout_s=timeout_s
                )
            )
        except CftError as exc:
            raise tool_error(exc) from exc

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
                le=MAX_TOTAL_ITERATIONS,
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
            return submitted_job(
                runtime.simerics.submit_continue(
                    parent_job_id,
                    total_iterations=total_iterations,
                    timeout_s=timeout_s,
                    save_result_interval=save_result_interval,
                )
            )
        except CftError as exc:
            raise tool_error(exc) from exc
