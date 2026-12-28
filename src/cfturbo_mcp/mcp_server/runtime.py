"""Service view consumed by MCP tool handlers.

The transport layer depends on this protocol, not on the composition root or
on concrete integrations.
"""

from __future__ import annotations

from typing import Any, Protocol

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.cfturbo.service import CfturboDesignService
from cfturbo_mcp.modules.designs.service import DesignService
from cfturbo_mcp.modules.desktop.service import DesktopCaptureService
from cfturbo_mcp.modules.jobs.service import JobService
from cfturbo_mcp.modules.preflight.service import PreflightService
from cfturbo_mcp.modules.simerics.experiments import PumpCurveService
from cfturbo_mcp.modules.simerics.npsh import NpshService
from cfturbo_mcp.modules.simerics.service import SimericsService


class Runtime(Protocol):
    config: ServerConfig
    jobs: JobService
    preflight: PreflightService
    desktop_capture: DesktopCaptureService
    terminal: Any
    designs: DesignService
    cfturbo: CfturboDesignService
    simerics: SimericsService
    experiments: PumpCurveService
    npsh: NpshService
