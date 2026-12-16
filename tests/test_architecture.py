"""Executable dependency-direction checks for the hexagonal package layout."""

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


def _assert_no_imports(layer: str, forbidden: set[str]) -> None:
    failures: list[str] = []
    for path in sorted((ROOT / layer).rglob("*.py")):
        for line, module in _imports(path):
            if module in forbidden or any(module.startswith(name + ".") for name in forbidden):
                failures.append(f"{path.relative_to(ROOT)}:{line} imports {module}")
    assert not failures, "\n".join(failures)


def test_domain_does_not_depend_on_outer_layers():
    _assert_no_imports(
        "domain",
        {"cfturbo_mcp.ports", "cfturbo_mcp.adapters", "cfturbo_mcp.application", "cfturbo_mcp.mcp_server"},
    )


def test_ports_only_depend_on_domain_and_standard_library():
    _assert_no_imports(
        "ports",
        {"cfturbo_mcp.adapters", "cfturbo_mcp.application", "cfturbo_mcp.jobs", "cfturbo_mcp.mcp_server"},
    )
    for path in (ROOT / "ports").glob("*.py"):
        for _, module in _imports(path):
            if module.startswith("cfturbo_mcp."):
                assert module.split(".")[1] in {"domain", "ports"}, f"{path.name} imports {module}"


def test_application_does_not_import_outer_or_concrete_layers():
    _assert_no_imports(
        "application",
        {"cfturbo_mcp.adapters", "cfturbo_mcp.jobs", "cfturbo_mcp.mcp_server", "cfturbo_mcp.composition"},
    )
    for path in (ROOT / "application").rglob("*.py"):
        for _, module in _imports(path):
            assert not module.startswith("xml."), f"{path.name} performs XML IO outside an adapter"
