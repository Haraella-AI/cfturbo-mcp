"""Command-line entry points.

Usage:
    python -m cfturbo_mcp serve --stdio [--state-dir PATH]
    python -m cfturbo_mcp preflight [--json]
    python -m cfturbo_mcp version
"""

from __future__ import annotations

import argparse
import json
import sys

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.version import SERVICE_NAME, __version__


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state-dir", default=None, help="Writable directory for SQLite, jobs and artifacts")
    parser.add_argument("--cfturbo-exe", default=None)
    parser.add_argument("--simerics-plus-exe", default=None)
    parser.add_argument("--simerics-mp-exe", default=None)
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
    parser.add_argument(
        "--retention-days",
        type=int,
        default=None,
        help="Days to keep terminal jobs, work directories and unreferenced artifacts; 0 disables (default 30)",
    )
    parser.add_argument(
        "--derived-retention-days",
        type=int,
        default=None,
        help="Days to keep standalone derived cases; 0 disables (default follows --retention-days)",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cfturbo-mcp")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run the MCP server")
    serve.add_argument("--stdio", action="store_true", help="Use MCP stdio transport")
    _common(serve)
    preflight = sub.add_parser("preflight", help="Print environment diagnostics")
    _common(preflight)
    preflight.add_argument("--json", action="store_true", dest="as_json")
    worker = sub.add_parser("worker", help="Internal detached job worker")
    worker.add_argument("job_id")
    _common(worker)
    sub.add_parser("version")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "version":
        print(f"{SERVICE_NAME} {__version__}")
        return 0
    config = ServerConfig.from_values(
        state_dir=args.state_dir,
        cfturbo_exe=args.cfturbo_exe,
        simerics_plus_exe=args.simerics_plus_exe,
        simerics_mp_exe=args.simerics_mp_exe,
        log_level=args.log_level,
        retention_days=args.retention_days,
        derived_retention_days=args.derived_retention_days,
    )
    if args.command == "preflight":
        from cfturbo_mcp.composition import fallback_preflight_report

        try:
            runtime = build_runtime(config)
        except Exception as exc:
            report = fallback_preflight_report(config, exc)
        else:
            report = runtime.preflight.run()
        if args.as_json:
            print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
        else:
            print(f"{report.service_name} {report.service_version}: {report.overall}")
            for check in report.checks:
                print(f"[{check.status:7}] {check.id}: {check.summary}")
        return 0 if report.overall != "blocked" else 2
    try:
        runtime = build_runtime(config)
    except Exception as exc:
        if args.command != "serve":
            raise
        from cfturbo_mcp.composition import fallback_preflight_report
        from cfturbo_mcp.mcp_server.server import create_diagnostics_server

        bootstrap_error = exc
        create_diagnostics_server(lambda: fallback_preflight_report(config, bootstrap_error)).run(transport="stdio")
        return 0
    if args.command == "worker":
        from cfturbo_mcp.worker import run_job

        return run_job(runtime, args.job_id)
    if not args.stdio:
        print("Only --stdio transport is implemented. Use: python -m cfturbo_mcp serve --stdio", file=sys.stderr)
        return 2
    # Import lazily so ``version`` and ``preflight`` stay lightweight.
    from cfturbo_mcp.mcp_server.server import create_server

    runtime.job_store.recover_stale_jobs()
    from cfturbo_mcp.composition import cleanup_expired_state, start_retention_cleanup

    cleanup_expired_state(runtime)
    stop_cleanup = start_retention_cleanup(runtime)
    try:
        create_server(runtime).run(transport="stdio")
    finally:
        stop_cleanup.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
