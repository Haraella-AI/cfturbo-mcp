"""Simerics case preparation, inspection, adoption, and derived-case MCP tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from cfturbo_mcp.mcp_server.responses import tool_error
from cfturbo_mcp.mcp_server.runtime import Runtime
from cfturbo_mcp.shared.errors import CftError


def register_simerics_case_tools(server: MCPServer, runtime: Runtime) -> None:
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
            raise tool_error(exc) from exc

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
            raise tool_error(exc) from exc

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
            raise tool_error(exc) from exc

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
            raise tool_error(exc) from exc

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
            raise tool_error(exc) from exc
