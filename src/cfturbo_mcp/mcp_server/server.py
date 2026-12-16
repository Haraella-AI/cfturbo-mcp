"""MCP server assembly.

Tool handlers are intentionally thin.  All persistence and diagnostics live
in the application/storage layers and can be tested without MCP.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from cfturbo_mcp.composition import Runtime, fallback_preflight_report
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.mcp_server.tools.cfturbo import register_cfturbo_tools
from cfturbo_mcp.mcp_server.tools.designs import register_design_tools
from cfturbo_mcp.mcp_server.tools.desktop import register_desktop_tools
from cfturbo_mcp.mcp_server.tools.experiments import register_experiment_tools
from cfturbo_mcp.mcp_server.tools.npsh import register_npsh_tools
from cfturbo_mcp.mcp_server.tools.simerics import register_simerics_tools
from cfturbo_mcp.mcp_server.tools.system import register_system_tools
from cfturbo_mcp.version import SERVICE_NAME, __version__

INSTRUCTIONS = (
    "CFturbo/Simerics engineering-control server: tools only execute requested actions, validate "
    "mechanics and return measurements/statistics. The model chooses parameters, continuation/stop "
    "strategy, thresholds, reference points, result interpretation and any engineering conclusion. "
    "Call env_preflight before automation. cft_parameters lists accepted ids/units; design_register "
    "copies an existing .cft into an immutable root Design; design_inspect reads stored values, "
    "observed modes/geometry/fluid fields, project-specific batch_inputs availability and lineage; "
    "candidate_fork creates a child Design with the same immutable "
    "project bytes; cft_apply_updates accepts parent_design_id and records the updated project as "
    "an immutable child with requested/realized/adjusted values. cft_export_simerics accepts an "
    "explicit design_id and records successful export/mesh/adopt/derive/run/continue provenance; "
    "design_inspect.related exposes those links. cft_apply_updates and "
    "cft_export_simerics submit jobs whose returned terminal_command must be run in a manually "
    "opened Windows Terminal. For Simerics: sim_inspect_case; sim_prepare_case; the first mesh is "
    "GUI-only and not automated: the user opens a prepared case in SimericsMP+ GUI and saves it, "
    "then sim_adopt_gui_mesh validates and registers that saved mesh; manual_guidance from "
    "sim_inspect_case describes these GUI-only steps. sim_set_operating_point and sim_set_solver "
    "for explicit bound derived cases; sim_run "
    "(explicit iterations and optional save_result_interval); sim_continue only when the model "
    "explicitly chooses it; pump_curve_run for one fixed-mesh multi-flow batch; pump_npsh_run for "
    "model-supplied NPSHa points; sim_get_results and sim_analyze for raw facts/statistics; "
    "sim_inspect_results reads an existing .out/integrals/stderr by path without a job or solver run. "
    "sim_get_results/sim_analyze/sim_inspect_results accept first_n,last_n,iteration_start/end,max_rows "
    "for bounded source-attributed per-iteration metrics, residuals and log diagnostics; "
    "app_list_windows and app_screenshot are read-only observation (no input/focus/restore); "
    "app_screenshot saves a PNG artifact and may return inline image content. "
    "sim_analyze merges only explicitly supplied, parent-linked history_job_ids. Use job_get to "
    "follow jobs; next_poll_ms is a polling hint. Results never include tool-authored convergence "
    "verdicts or engineering authorization labels; large logs and binaries remain files."
)


def create_server(runtime: Runtime) -> MCPServer:
    server = MCPServer(
        name=SERVICE_NAME,
        title="CFturbo design control",
        description="Setup diagnostics and durable job inspection for CFturbo → Simerics workflows.",
        instructions=INSTRUCTIONS,
        version=__version__,
    )
    register_system_tools(server, runtime)
    register_desktop_tools(server, runtime)
    register_design_tools(server, runtime)
    register_cfturbo_tools(server, runtime)
    register_simerics_tools(server, runtime)
    register_experiment_tools(server, runtime)
    register_npsh_tools(server, runtime)
    return server


def create_diagnostics_server(config: ServerConfig, bootstrap_error: Exception) -> MCPServer:
    """Serve only env_preflight when durable storage cannot be initialized."""
    server = MCPServer(
        name=SERVICE_NAME,
        title="CFturbo design control (diagnostics only)",
        description=(
            "Runtime bootstrap failed. Only env_preflight is available so the user can "
            "inspect the blocked state directory and configuration."
        ),
        version=__version__,
    )

    @server.tool(
        name="env_preflight",
        description=(
            "Diagnostics-only fallback. Reports why the full runtime could not initialize, "
            "including state directory, SQLite, executable and capability checks."
        ),
    )
    def env_preflight() -> dict[str, object]:
        report = fallback_preflight_report(config, bootstrap_error)
        return report.model_dump(mode="json")

    return server
