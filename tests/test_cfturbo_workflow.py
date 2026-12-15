from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.jobs import JobState
from cfturbo_mcp.jobs.runner import run_job


SOURCE = '<?xml version="1.0" encoding="UTF-8"?><CFturboFile Version="2026.2.0.0"><CFturboProject><Title>fixture</Title></CFturboProject></CFturboFile>'


def _runtime(tmp_path):
    apps = tmp_path / "apps"
    apps.mkdir()
    cft = apps / "CFturbo.exe"
    cft.write_bytes(b"MZ" + b"0" * 32)
    plus = apps / "SimericsMP+.exe"
    plus.write_bytes(b"MZ" + b"0" * 32)
    config = ServerConfig.from_values(
        state_dir=tmp_path / "state", cfturbo_exe=cft,
        simerics_plus_exe=plus, simerics_mp_exe=apps / "SimericsMP.exe",
    )
    return build_runtime(config)


class FakeTerminal:
    """Behaves like the interactive worker at the file boundary, without launching CFturbo."""

    def __init__(self, *, export_ok=True):
        self.calls = []
        self.export_ok = export_ok

    def health(self):
        return {"status": "ready", "state": "idle", "pid": 1}

    def execute(self, kind, payload, *, timeout_s):
        self.calls.append((kind, payload, timeout_s))
        work = Path(payload["working_dir"])
        if kind == "cfturbo.batch_update":
            batch = ET.parse(work / payload["batch_file"]).getroot()
            dp = batch.find(".//DesignPoint_Pump")
            # Simulate CFturbo auto-adjusting one value slightly.
            result = '''<?xml version="1.0" encoding="UTF-8"?>
<CFturboFile Version="2026.2"><CFturboBatchProject InputFile=".\\input.cft"><Updates>
<CFturboProject Type="Object" Version="2026.2"><DesignPoint_Pump Type="Object">
{values}
</DesignPoint_Pump></CFturboProject></Updates>
<BatchAction Type="Object" Name="Save"><OutputFile>updated.cft</OutputFile><State Type="Enum">{state}</State></BatchAction>
<Output/></CFturboBatchProject></CFturboFile>'''
            values = []
            for child in dp:
                value = float(child.text) * (1.002 if child.tag == "Head" else 1.0)
                values.append(f'<{child.tag} Type="Float" Unit="{child.attrib.get("Unit", "")}">{value:.17g}</{child.tag}>')
            (work / "input.cft-res").write_text(result.format(values="\n".join(values), state="success"), encoding="utf-8")
            (work / "updated.cft").write_text(SOURCE, encoding="utf-8")
            (work / payload["log_file"]).write_text("Batch mode terminated. Export-like test fixture.\n", encoding="utf-8")
            return {"status": "process_returned", "returncode": -1073741510, "duration_ms": 1234}
        if kind == "cfturbo.export":
            (work / "input.spro").write_text("<simulation program='SimericsMP'/>", encoding="utf-8")
            (work / "input.sdsp").write_text("<views/>", encoding="utf-8")
            (work / "input_Co1_A.stl").write_bytes(b"solid a\nendsolid a\n")
            (work / "input_Co2_B.stl").write_bytes(b"solid b\nendsolid b\n")
            marker = "Export completed successfully!" if self.export_ok else "Export canceled! Requirements not complied!"
            (work / payload["log_file"]).write_text(marker, encoding="utf-8")
            return {"status": "process_returned", "returncode": -1073741510, "duration_ms": 5000}
        raise AssertionError(kind)


def test_background_job_updates_cft_and_reports_realized_values(tmp_path):
    runtime = _runtime(tmp_path)
    fake = FakeTerminal()
    runtime.cfturbo.terminal = fake
    source = tmp_path / "source.cft"
    source.write_text(SOURCE, encoding="utf-8")
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    payload = {"source_cft": str(source), "updates": {"design.flow_rate_m3h": 522.0, "design.head_m": 160.0}, "timeout_s": 60}
    job = runtime.job_store.create_job("cft_apply_updates", "cfturbo", payload)

    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.state == JobState.SUCCEEDED
    assert done.result["realized"]["design.flow_rate_m3h"] == 522.0
    assert done.result["realized"]["design.head_m"] == 160.32
    assert done.result["adjusted"]["design.head_m"]["requested"] == 160.0
    assert done.result["cf_fturbo_batch_state"] == "success"
    assert Path(done.result["output_cft"]).is_file()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
    assert fake.calls[0][0] == "cfturbo.batch_update"
    batch = ET.parse(tmp_path / "state" / "jobs" / job.id / "work" / "update.cft-batch").getroot()
    assert float(batch.findtext(".//QFlow")) == 0.145
    assert batch.find(".//QFlow").attrib["Unit"] == "m³/s"
    roles = {item.role for item in runtime.job_store.artifacts(job.id)}
    assert {"design.updated.cft", "design.result.cft-res", "log.cf-turbo-cli.log"} <= roles


def test_export_job_validates_log_and_artifacts(tmp_path):
    runtime = _runtime(tmp_path)
    runtime.cfturbo.terminal = FakeTerminal()
    source = tmp_path / "source.cft"
    source.write_text(SOURCE, encoding="utf-8")
    job = runtime.job_store.create_job("cft_export_simerics", "cfturbo", {"source_cft": str(source), "timeout_s": 60})
    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.state == JobState.SUCCEEDED
    assert done.result["stl_count"] == 2
    assert done.result["export_completed_marker"] is True
    roles = [item.role for item in runtime.job_store.artifacts(job.id)]
    assert "simerics.spro" in roles and "simerics.sdsp" in roles and "simerics.stl.01" in roles


def test_export_without_success_marker_fails_job(tmp_path):
    runtime = _runtime(tmp_path)
    runtime.cfturbo.terminal = FakeTerminal(export_ok=False)
    source = tmp_path / "source.cft"
    source.write_text(SOURCE, encoding="utf-8")
    job = runtime.job_store.create_job("cft_export_simerics", "cfturbo", {"source_cft": str(source), "timeout_s": 60})
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "WORKFLOW_VALIDATION_FAILED"
    assert "success marker" in failed.error_message
