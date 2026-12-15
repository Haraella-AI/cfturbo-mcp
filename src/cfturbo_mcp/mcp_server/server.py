"""MCP server assembly.

Tool handlers are intentionally thin.  All persistence and diagnostics live
in the application/storage layers and can be tested without MCP.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.mcp_server.tools.cfturbo import register_cfturbo_tools
from cfturbo_mcp.mcp_server.tools.system import register_system_tools
from cfturbo_mcp.version import SERVICE_NAME, __version__

INSTRUCTIONS = """\
CFturbo/Simerics engineering-control server. Call env_preflight before attempting automation: it reports executable discovery, storage, the interactive Windows Terminal worker and capability flags. cft_parameters lists accepted semantic parameter ids and units; cft_apply_updates and cft_export_simerics submit asynchronous durable jobs and return job_id. Use job_get to follow a job and never treat a process exit code as proof of success. Results include next_poll_ms for running jobs; do not poll faster. Large logs and binary artifacts are files, not inline content. Simerics mesh/solve adapters are not implemented yet and have false capability flags.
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
    return server
