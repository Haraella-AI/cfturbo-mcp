"""Simerics result retrieval, inspection, and analysis MCP tools."""

from __future__ import annotations

from typing import Annotated, Any, cast

from mcp.server.mcpserver import MCPServer
from pydantic import Field, StringConstraints

from cfturbo_mcp.mcp_server.presentation import strip_legacy_model_verdicts
from cfturbo_mcp.mcp_server.responses import tool_error
from cfturbo_mcp.mcp_server.runtime import Runtime
from cfturbo_mcp.shared.errors import CftError

JobId = Annotated[str, StringConstraints(pattern=r"^job_[0-9a-f]{16}$")]


def register_simerics_result_tools(server: MCPServer, runtime: Runtime) -> None:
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
            return cast(
                dict[str, Any],
                strip_legacy_model_verdicts(
                    runtime.simerics.get_results(
                        job_id,
                        first_n=first_n,
                        last_n=last_n,
                        iteration_start=iteration_start,
                        iteration_end=iteration_end,
                        max_rows=max_rows,
                    )
                ),
            )
        except CftError as exc:
            raise tool_error(exc) from exc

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
            raise tool_error(exc) from exc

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
            raise tool_error(exc) from exc
