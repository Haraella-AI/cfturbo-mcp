"""CFturbo design-point update and Simerics export tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from cfturbo_mcp.mcp_server.responses import submitted_job, tool_error
from cfturbo_mcp.mcp_server.runtime import Runtime
from cfturbo_mcp.modules.designs.models import DESIGN_ID_PATTERN
from cfturbo_mcp.shared.errors import CftError


def register_cfturbo_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="cft_parameters",
        description=(
            "List the unit-explicit CFturbo design parameters accepted by cft_apply_updates for this "
            "server version. Uniform and hub/shroud blade-angle parameters are all listed statically; "
            "whether the hub/shroud pair applies to a specific project depends on its blade geometry "
            "mode (3D FreeForm/RuledSurface only) and is reported by design_inspect.batch_inputs."
        ),
    )
    def cft_parameters() -> dict[str, Any]:
        return runtime.cfturbo.parameters()

    @server.tool(
        name="cft_apply_updates",
        description=(
            "Submit a CFturbo batch update of registered, unit-explicit design/hydraulic parameters. "
            "Provide source_cft directly, or parent_design_id to use its immutable stored snapshot. "
            "Impeller updates address the radial-impeller component by the Name actually saved in "
            "the source project (for example '[Impeller_1]'), never a hard-coded name. "
            "When parent_design_id is supplied the successful result is recorded as a child design "
            "with the requested/realized/adjusted values and job id; a pinned source_cft may also be "
            "supplied if its bytes match the parent. Returns a job_id and terminal_command; execute "
            "that command in a manually opened Windows Terminal. Validates realized values and "
            "CFturbo's automatic adjustments in .cft-res and the saved project, and reports saved "
            "geometry_diff, INFO-level CFturbo hints, and derived-mode consistency diagnostics. "
            "Hub/shroud blade-angle parameters require a 3D blade geometry mode (FreeForm/RuledSurface "
            "with a Linear/User spanwise distribution); requests on Cylindrical/Radial/Curved/Straight "
            "blades are rejected at submission. Updates using blade-angle parameters unlock the "
            "automatic angle update in an isolated job copy and report manual_unlock. "
            "Optionally exports CFturbo PerformanceData 1D curves and/or batch geometry constraints."
        ),
    )
    def cft_apply_updates(
        updates: Annotated[
            dict[str, float | int],
            Field(
                description=(
                    "Map of semantic parameter ids from cft_parameters to numeric values in each id's declared unit"
                )
            ),
        ],
        source_cft: Annotated[
            str | None,
            Field(
                description=(
                    "Absolute path to an existing CFturbo .cft project; optional when parent_design_id is supplied"
                )
            ),
        ] = None,
        parent_design_id: Annotated[
            str | None,
            Field(
                pattern=DESIGN_ID_PATTERN,
                description=(
                    "Optional immutable parent design; pins its snapshot and records the updated design as its child"
                ),
            ),
        ] = None,
        label: Annotated[
            str | None,
            Field(description="Optional label for the recorded child design"),
        ] = None,
        timeout_s: Annotated[
            int, Field(ge=5, le=900, description="Maximum wall time for the CFturbo batch process")
        ] = 120,
        include_performance_1d: Annotated[
            bool,
            Field(
                description=(
                    "Also export CFturbo PerformanceData (.cft-pp) in the same batch and return the 1D "
                    "curves plus design-point efficiency/head; results carry evidence_level='1D'"
                )
            ),
        ] = False,
        include_geometry_constraints: Annotated[
            bool,
            Field(
                description=(
                    "Also request CFturbo's <Output> geometry constraints from .cft-res "
                    "(MaxSphereRadius, B2B LE/TE, H2S TE in metres)"
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_update(
                updates,
                source_cft=source_cft,
                parent_design_id=parent_design_id,
                label=label,
                timeout_s=timeout_s,
                include_performance_1d=include_performance_1d,
                include_geometry_constraints=include_geometry_constraints,
            )
            return submitted_job(job, include_terminal=True, terminal_command=runtime.terminal.manual_command())
        except CftError as exc:
            raise tool_error(exc) from exc

    @server.tool(
        name="cft_evaluate_candidates",
        description=(
            "Submit one asynchronous CFturbo job that screens a list of candidate parameter "
            "updates against the same source snapshot. Each candidate is evaluated independently "
            "with realized-value validation, saved-project geometry_diff, optional PerformanceData "
            "1D curves/design-point values and optional batch geometry constraints (defaults True). "
            "Results are CFturbo 1D/geometry facts only (evidence_level='1D'), not CFD or test "
            "evidence. The job writes per-point artifacts plus JSON/CSV summary and checkpoint files; "
            "a failed point is recorded without discarding completed points. With parent_design_id, "
            "each successful candidate is recorded as an immutable child Design. Returns job_id and "
            "the terminal_command to run manually in Windows Terminal; poll job_get for progress."
        ),
    )
    def cft_evaluate_candidates(
        candidates: Annotated[
            list[dict[str, Any]],
            Field(
                description=(
                    "Non-empty list (max 200) of candidate objects {'label': optional string, "
                    "'updates': {semantic parameter id: value in the id's declared unit}}. Each "
                    "candidate is evaluated independently from the same source snapshot."
                )
            ),
        ],
        source_cft: Annotated[
            str | None,
            Field(
                description=(
                    "Absolute path to an existing CFturbo .cft project; optional when parent_design_id is supplied"
                )
            ),
        ] = None,
        parent_design_id: Annotated[
            str | None,
            Field(
                pattern=DESIGN_ID_PATTERN,
                description=(
                    "Optional immutable parent design; successful candidates are recorded as its "
                    "direct children with requested/realized/adjusted and diagnostics"
                ),
            ),
        ] = None,
        include_performance_1d: Annotated[
            bool,
            Field(
                description=(
                    "Export PerformanceData (.cft-pp) per candidate and return design-point "
                    "efficiency/head plus per-point curve artifact (default True)"
                )
            ),
        ] = True,
        include_geometry_constraints: Annotated[
            bool,
            Field(
                description=(
                    "Request CFturbo <Output> geometry constraints per candidate from .cft-res (default True)"
                )
            ),
        ] = True,
        per_candidate_timeout_s: Annotated[
            int,
            Field(ge=5, le=900, description="Maximum CFturbo wall time for each candidate"),
        ] = 120,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_evaluate_candidates(
                candidates,
                source_cft=source_cft,
                parent_design_id=parent_design_id,
                include_performance_1d=include_performance_1d,
                include_geometry_constraints=include_geometry_constraints,
                per_candidate_timeout_s=per_candidate_timeout_s,
            )
            return submitted_job(job, include_terminal=True, terminal_command=runtime.terminal.manual_command())
        except CftError as exc:
            raise tool_error(exc) from exc

    @server.tool(
        name="cft_prepare_manual_design",
        description=(
            "Create a new immutable CFturbo Design copy with manual-mode flags set, without "
            "running CFturbo. Optionally disables main-dimension AutoUpdate and switches "
            "d2Type/b2Type to NONE, disables blade-angle AutoUpdate1/2, and/or disables "
            "efficiency ParaEffAutoUpdate. The source Design is never modified; every before/after "
            "field change is recorded under changes.manualization. This does not recompute or "
            "validate 1D performance; re-evaluate the returned Design before using its results. "
            "A later CFturbo batch save may normalize d2Type/b2Type back to Psi/b2d2 while keeping "
            "AutoUpdate=False; such changes are reported by geometry_diff and mode_consistency."
        ),
    )
    def cft_prepare_manual_design(
        source_cft: Annotated[
            str | None,
            Field(
                description=(
                    "Absolute path to an existing CFturbo .cft project; optional when parent_design_id is supplied"
                )
            ),
        ] = None,
        parent_design_id: Annotated[
            str | None,
            Field(
                pattern=DESIGN_ID_PATTERN,
                description=(
                    "Optional immutable parent Design; the manualized copy becomes its child when supplied"
                ),
            ),
        ] = None,
        label: Annotated[str | None, Field(description="Optional label for the new manualized Design")] = None,
        note: Annotated[str | None, Field(description="Optional provenance note")] = None,
        manual_main_dimensions: Annotated[
            bool,
            Field(description="Set AutoUpdate=False and d2Type/b2Type=NONE (default True)"),
        ] = True,
        manual_blade_angles: Annotated[
            bool,
            Field(description="Set BladeProperties AutoUpdate1/2=False (default True)"),
        ] = True,
        manual_efficiency: Annotated[
            bool,
            Field(description="Set MainDimensionsElement ParaEffAutoUpdate=False (default True)"),
        ] = True,
    ) -> dict[str, Any]:
        try:
            return runtime.cfturbo.prepare_manual_design(
                source_cft=source_cft,
                parent_design_id=parent_design_id,
                label=label,
                note=note,
                manual_main_dimensions=manual_main_dimensions,
                manual_blade_angles=manual_blade_angles,
                manual_efficiency=manual_efficiency,
            )
        except CftError as exc:
            raise tool_error(exc) from exc

    @server.tool(
        name="cft_export_simerics",
        description=(
            "Submit a CFturbo Simerics export and return a job_id plus terminal_command immediately. "
            "Run terminal_command in a manually opened Windows Terminal; the one-shot worker exits "
            "after the job. Validates the pinned source, completion log and generated .spro/.sdsp/STL "
            "files. With design_id it exports that stored Design and records the successful export "
            "and design provenance for downstream prepare/adopt/run traceability."
        ),
    )
    def cft_export_simerics(
        source_cft: Annotated[
            str | None,
            Field(
                description=("Absolute path to an existing CFturbo .cft project; optional when design_id is supplied")
            ),
        ] = None,
        design_id: Annotated[
            str | None,
            Field(
                pattern=DESIGN_ID_PATTERN,
                description=(
                    "Optional stored Design origin. Exports its immutable snapshot and records a "
                    "successful export/provenance link; if source_cft is also supplied its bytes must match"
                ),
            ),
        ] = None,
        timeout_s: Annotated[
            int, Field(ge=5, le=900, description="Maximum wall time for the CFturbo export process")
        ] = 240,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_export(source_cft, design_id=design_id, timeout_s=timeout_s)
            return submitted_job(job, include_terminal=True, terminal_command=runtime.terminal.manual_command())
        except CftError as exc:
            raise tool_error(exc) from exc
