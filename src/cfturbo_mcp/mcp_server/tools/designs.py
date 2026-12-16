"""Immutable CFturbo design snapshots and candidate lineage tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.designs import DESIGN_ID_PATTERN
from cfturbo_mcp.domain.errors import CftError


def register_design_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="design_register",
        description=(
            "Copy an existing CFturbo .cft project into the immutable artifact store and register it "
            "as a root Design. Returns its design_id, observed parameters/geometry, artifact hash and "
            "lineage. Does not run CFturbo or modify the source."
        ),
    )
    def design_register(
        source_cft: Annotated[str, Field(description="Absolute path to an existing CFturbo .cft project")],
        label: Annotated[str | None, Field(description="Optional human-readable design label")] = None,
        note: Annotated[str | None, Field(description="Optional provenance note")] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.designs.register(source_cft, label=label, note=note)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="design_inspect",
        description=(
            "Read-only inspection of either a stored design_id or an unregistered source_cft (exactly "
            "one). Returns unit-explicit input values read from the actual .cft, observed impeller "
            "geometry and read-only mode/coefficient/fluid fields, project-specific batch_inputs "
            "assessed from actual element presence and known CFturbo 2026.2 modes, artifact "
            "hash/version, and for a stored design its parent, immutable change record, ancestors "
            "and direct children. Batch availability is software capability, not engineering "
            "suitability. Never modifies or registers a design."
        ),
    )
    def design_inspect(
        design_id: Annotated[
            str | None,
            Field(pattern=DESIGN_ID_PATTERN, description="Design id to inspect in the lineage store"),
        ] = None,
        source_cft: Annotated[
            str | None,
            Field(description="Absolute path to inspect without registering"),
        ] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.designs.inspect(design_id=design_id, source_cft=source_cft)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="candidate_fork",
        description=(
            "Create a new immutable candidate Design from an existing design's stored snapshot, "
            "with parent_design_id and optional label/note. The CFturbo bytes and hash are shared; "
            "no parameter is modified and CFturbo is not run. Use the returned design_id as "
            "parent_design_id when explicitly applying an update."
        ),
    )
    def candidate_fork(
        parent_design_id: Annotated[str, Field(pattern=DESIGN_ID_PATTERN, description="Existing design to fork")],
        label: Annotated[str | None, Field(description="Optional label for the candidate")] = None,
        note: Annotated[str | None, Field(description="Optional candidate rationale/provenance note")] = None,
    ) -> dict[str, Any]:
        try:
            return runtime.designs.fork(parent_design_id, label=label, note=note)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
