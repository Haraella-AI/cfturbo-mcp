"""MCP server assembly.

Tool handlers are intentionally thin. Persistence, diagnostics, and external
process control live outside the transport layer and can be tested without MCP.
"""

from __future__ import annotations

from collections.abc import Callable

from mcp.server.mcpserver import MCPServer

from cfturbo_mcp.mcp_server.instructions import INSTRUCTIONS
from cfturbo_mcp.mcp_server.runtime import Runtime
from cfturbo_mcp.mcp_server.tools.cfturbo import register_cfturbo_tools
from cfturbo_mcp.mcp_server.tools.designs import register_design_tools
from cfturbo_mcp.mcp_server.tools.desktop import register_desktop_tools
from cfturbo_mcp.mcp_server.tools.experiments import register_experiment_tools
from cfturbo_mcp.mcp_server.tools.npsh import register_npsh_tools
from cfturbo_mcp.mcp_server.tools.simerics_cases import register_simerics_case_tools
from cfturbo_mcp.mcp_server.tools.simerics_results import register_simerics_result_tools
from cfturbo_mcp.mcp_server.tools.simerics_runs import register_simerics_run_tools
from cfturbo_mcp.mcp_server.tools.system import register_system_tools
from cfturbo_mcp.modules.preflight.service import PreflightReport
from cfturbo_mcp.version import SERVICE_NAME, __version__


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
    register_simerics_case_tools(server, runtime)
    register_simerics_run_tools(server, runtime)
    register_simerics_result_tools(server, runtime)
    register_experiment_tools(server, runtime)
    register_npsh_tools(server, runtime)
    return server


def create_diagnostics_server(report_factory: Callable[[], PreflightReport]) -> MCPServer:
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
        report = report_factory()
        return report.model_dump(mode="json")

    return server
