"""End-to-end MCP handshake against the real stdio subprocess.

The test uses synchronous anonymous pipes because asyncio's Windows subprocess
transport uses named pipes that the development sandbox blocks.  MCP stdio is
newline-delimited JSON; the real DSH client uses its Node transport.
"""

from __future__ import annotations

import json
import os
import subprocess

from cfturbo_mcp.integrations.jobs.launcher import windowless_python
from cfturbo_mcp.modules.simerics.limits import MAX_RUN_ITERATIONS, MAX_TOTAL_ITERATIONS


class Rpc:
    def __init__(self, state_dir):
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        self.process = subprocess.Popen(
            [windowless_python(), "-m", "cfturbo_mcp", "serve", "--stdio", "--state-dir", str(state_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            bufsize=1,
        )
        self.next_id = 0

    def send(self, method, params=None, *, notification=False):
        message = {"jsonrpc": "2.0", "method": method}
        if not notification:
            self.next_id += 1
            message["id"] = self.next_id
        if params is not None:
            message["params"] = params
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def read(self):
        line = self.process.stdout.readline()
        assert line, f"MCP server closed stdout; stderr={self.process.stderr.read()}"
        return json.loads(line)

    def call(self, method, params=None):
        self.send(method, params)
        return self.read()

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            raise
        return self.process.stderr.read()


def test_mcp_lists_and_calls_first_milestone_tools(tmp_path):
    rpc = Rpc(tmp_path / "state")
    try:
        init = rpc.call(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1"},
            },
        )
        assert init["result"]["serverInfo"]["name"] == "cfturbo-mcp"
        rpc.send("notifications/initialized", {}, notification=True)

        tools = rpc.call("tools/list", {})
        by_name = {tool["name"]: tool for tool in tools["result"]["tools"]}
        assert set(by_name) == {
            "env_preflight",
            "app_list_windows",
            "app_screenshot",
            "job_get",
            "job_cancel",
            "design_register",
            "design_inspect",
            "candidate_fork",
            "cft_parameters",
            "cft_apply_updates",
            "cft_evaluate_candidates",
            "cft_prepare_manual_design",
            "cft_export_simerics",
            "sim_inspect_case",
            "sim_adopt_gui_mesh",
            "sim_run",
            "sim_get_results",
            "sim_inspect_results",
            "sim_set_operating_point",
            "sim_analyze",
            "pump_curve_run",
            "sim_continue",
            "sim_prepare_case",
            "sim_set_solver",
            "pump_npsh_run",
        }
        assert by_name["sim_run"]["inputSchema"]["properties"]["iterations"]["maximum"] == MAX_RUN_ITERATIONS
        assert (
            by_name["sim_continue"]["inputSchema"]["properties"]["total_iterations"]["maximum"] == MAX_TOTAL_ITERATIONS
        )
        assert "capability flags" in by_name["env_preflight"]["description"]
        assert "job_id" in by_name["job_get"]["inputSchema"]["properties"]

        called = rpc.call("tools/call", {"name": "env_preflight", "arguments": {}})
        assert not called["result"].get("isError")
        payload = json.loads(called["result"]["content"][0]["text"])
        assert payload["service_name"] == "cfturbo-mcp"
        assert payload["capabilities"]["mcp.core"] is True
        assert payload["capabilities"]["cfturbo.batch"] is True
        assert payload["capabilities"]["simerics.run"] is True
        assert payload["capabilities"]["simerics.adopt_gui_mesh"] is True
        assert payload["terminal_bridge"]["status"] == "on_demand"
        assert payload["state_dir"] == str((tmp_path / "state").resolve())

        parameters = rpc.call("tools/call", {"name": "cft_parameters", "arguments": {}})
        param_payload = json.loads(parameters["result"]["content"][0]["text"])
        assert {item["id"] for item in param_payload["parameters"]} == {
            "design.flow_rate_m3s",
            "design.flow_rate_m3h",
            "design.head_m",
            "design.speed_rpm",
            "design.speed_rps",
            "design.inlet_total_pressure_pa",
            "impeller.outlet_diameter_m",
            "impeller.outlet_width_m",
            "impeller.suction_diameter_m",
            "impeller.hub_diameter_m",
            "impeller.blade_count",
            "impeller.blade_angle_le_deg",
            "impeller.blade_angle_te_deg",
            "impeller.blade_angle_le_hub_deg",
            "impeller.blade_angle_le_shroud_deg",
            "impeller.blade_angle_te_hub_deg",
            "impeller.blade_angle_te_shroud_deg",
            "volute.swirl_exponent",
            "volute.wrap_angle_deg",
            "volute.diffuser_diameter_m",
            "volute.diffuser_growth_ratio",
            "volute.diffuser_height_offset_m",
            "volute.cutwater_phi_deg",
            "inlet.loss_coefficient",
        }

        # A syntactically valid but unknown id must become a visible tool error.
        missing = rpc.call("tools/call", {"name": "job_get", "arguments": {"job_id": "job_0000000000000000"}})
        assert missing["result"]["isError"] is True
        assert "JOB_NOT_FOUND" in missing["result"]["content"][0]["text"]
    finally:
        stderr = rpc.close()
    # The SDK reports the expected ToolError on stderr; stdout stayed pure JSON-RPC.
    assert "Traceback" not in stderr
    assert "JOB_NOT_FOUND" in stderr


def test_mcp_starts_in_diagnostics_only_mode_for_unusable_state_dir(tmp_path):
    state_file = tmp_path / "occupied"
    state_file.write_text("not a directory", encoding="utf-8")
    rpc = Rpc(state_file)
    try:
        init = rpc.call(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1"},
            },
        )
        assert init["result"]["serverInfo"]["name"] == "cfturbo-mcp"
        rpc.send("notifications/initialized", {}, notification=True)
        tools = rpc.call("tools/list", {})
        assert [tool["name"] for tool in tools["result"]["tools"]] == ["env_preflight"]
        called = rpc.call("tools/call", {"name": "env_preflight", "arguments": {}})
        assert not called["result"].get("isError")
        payload = json.loads(called["result"]["content"][0]["text"])
        assert payload["overall"] == "blocked"
        checks = {item["id"]: item["status"] for item in payload["checks"]}
        assert checks["runtime.bootstrap"] == "error"
        assert checks["state_dir"] == "error"
        assert payload["capabilities"]["simerics.run"] is False
    finally:
        stderr = rpc.close()
    assert "Traceback" not in stderr
