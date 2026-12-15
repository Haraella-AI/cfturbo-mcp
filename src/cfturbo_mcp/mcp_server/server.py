"""MCP server assembly.

Tool handlers are intentionally thin.  All persistence and diagnostics live
in the application/storage layers and can be tested without MCP.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.mcp_server.tools.cfturbo import register_cfturbo_tools
from cfturbo_mcp.mcp_server.tools.simerics import register_simerics_tools
from cfturbo_mcp.mcp_server.tools.experiments import register_experiment_tools
from cfturbo_mcp.mcp_server.tools.npsh import register_npsh_tools
from cfturbo_mcp.mcp_server.tools.system import register_system_tools
from cfturbo_mcp.version import SERVICE_NAME, __version__

INSTRUCTIONS = """\
CFturbo/Simerics engineering-control server. Call env_preflight before attempting automation: it reports executable discovery, storage, the on-demand CFturbo terminal and capability flags. cft_parameters lists accepted semantic parameter ids and units; cft_apply_updates and cft_export_simerics submit asynchronous durable jobs and return job_id; CFturbo jobs need the returned terminal_command run in a manually opened Windows Terminal. For Simerics use sim_inspect_case, sim_mesh (GUI first mesh on a fresh export), optional sim_set_operating_point (derived flow/pressure/speed case reusing SGrd), sim_run (background Plus solver on GUI-meshed SPRO+SGrd), sim_continue (restart from a prior job's final .sres with a larger total iteration limit), pump_curve_run (multi-flow fixed-mesh experiment), sim_get_results and sim_analyze. Use job_get to follow a job and never treat a process exit code as proof of success. Results include next_poll_ms for running jobs; do not poll faster. Smoke runs are not engineering convergence approval; large logs and binary artifacts remain files.
"""


def create_server(runtime: Runtime) -> MCPServer:
    server = MCPServer(
        name=SERVICE_NAME,
        title="CFturbo design control",
        description="Setup diagnostics and durable job inspection for CFturbo → Simerics workflows.",
        instructions=INSTRUCTIONS,
        version=__version__,
    )
    register_system_tools(server, runtime)
    register_cfturbo_tools(server, runtime)
    register_simerics_tools(server, runtime)
    register_experiment_tools(server, runtime)
    register_npsh_tools(server, runtime)
    return server
