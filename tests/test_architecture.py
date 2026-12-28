"""Executable dependency-direction checks for the feature-module package layout."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "cfturbo_mcp"


def _imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    result: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.append((node.lineno, node.module))
    return result


def _assert_internal_prefixes(layer: str, allowed: set[str]) -> None:
    failures: list[str] = []
    for path in sorted((ROOT / layer).rglob("*.py")):
        for line, module in _imports(path):
            if not module.startswith("cfturbo_mcp."):
                continue
            target = module.split(".")[1]
            if target not in allowed:
                failures.append(f"{path.relative_to(ROOT)}:{line} imports {module}")
    assert not failures, "\n".join(failures)


def test_shared_only_depends_on_shared():
    _assert_internal_prefixes("shared", {"shared"})


def test_modules_do_not_import_adapters_transport_or_entrypoints():
    _assert_internal_prefixes("modules", {"shared", "modules", "config", "version", "logging"})


def test_integrations_do_not_import_transport_or_entrypoints():
    _assert_internal_prefixes("integrations", {"shared", "modules", "integrations", "config", "version", "logging"})


def test_mcp_transport_does_not_import_integrations_composition_or_worker():
    _assert_internal_prefixes("mcp_server", {"shared", "modules", "mcp_server", "config", "version", "logging"})


def test_modules_do_not_parse_cfturbo_or_simerics_xml():
    failures: list[str] = []
    for path in sorted((ROOT / "modules").rglob("*.py")):
        for line, module in _imports(path):
            if module == "xml" or module.startswith("xml."):
                failures.append(f"{path.relative_to(ROOT)}:{line} imports {module}")
    assert not failures, "\n".join(failures)


def test_superseded_technical_layer_directories_are_gone():
    for name in ("domain", "ports", "application", "adapters", "jobs"):
        assert not (ROOT / name).exists(), f"legacy layer directory still exists: {name}"


def test_source_has_no_imports_from_superseded_layers():
    failures: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        for line, module in _imports(path):
            if module.startswith("cfturbo_mcp.") and module.split(".")[1] in {
                "domain",
                "ports",
                "application",
                "adapters",
                "jobs",
            }:
                failures.append(f"{path.relative_to(ROOT)}:{line} imports {module}")
    assert not failures, "\n".join(failures)
