from __future__ import annotations

from cfturbo_mcp.mcp_server.responses import submitted_job
from cfturbo_mcp.modules.jobs.models import JobRecord


def _job() -> JobRecord:
    return JobRecord(
        id="job_0123456789abcdef",
        operation="pump_curve_run",
        resource="experiments",
    )


def test_submitted_job_has_one_acknowledgement_shape():
    assert submitted_job(_job()) == {
        "job_id": "job_0123456789abcdef",
        "state": "queued",
        "operation": "pump_curve_run",
        "resource": "experiments",
        "status_tool": "job_get",
        "next_poll_ms": 1000,
    }


def test_cfturbo_acknowledgement_adds_terminal_fields_only_when_requested():
    view = submitted_job(_job(), include_terminal=True, terminal_command="run worker")
    assert view["terminal_mode"] == "on_demand"
    assert view["terminal_command"] == "run worker"
