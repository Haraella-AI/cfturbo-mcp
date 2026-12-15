"""Generate CFturbo batch update XML and parse its result contract."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

from cfturbo_mcp.domain.parameters import PARAMETERS_BY_ELEMENT


def render_update_batch(
    *,
    input_file: str,
    output_file: str,
    updates_internal: dict[tuple[tuple[str, ...], str], float],
    version: str = "2026.2",
) -> str:
    """Render a minimal CFturbo 2026.2 update file for design-point inputs.

    Values are already in CFturbo internal units.  Semantic API units are
    converted by ``domain.parameters`` before this function is called.
    """
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f'<CFturboFile Version="{escape(version)}">',
        f'\t<CFturboBatchProject InputFile=".{chr(92)}{escape(input_file)}">',
        "\t\t<Updates>",
        f'\t\t\t<CFturboProject Type="Object" Version="{escape(version)}">',
    ]
    # Only the validated design-point parent is in the first registry.
    by_parent: dict[tuple[str, ...], list[tuple[str, float]]] = {}
    for (parent, tag), value in updates_internal.items():
        if (parent, tag) not in PARAMETERS_BY_ELEMENT:
            raise ValueError(f"unregistered CFturbo element: {parent}/{tag}")
        by_parent.setdefault(parent, []).append((tag, value))
    for parent, entries in by_parent.items():
        if parent != ("DesignPoint_Pump",):
            raise ValueError(f"unsupported parent in first milestone: {parent}")
        lines.append('\t\t\t\t<DesignPoint_Pump Type="Object">')
        for tag, value in entries:
            spec = PARAMETERS_BY_ELEMENT[((parent), tag)]
            # Attribute text is from a fixed local registry, not caller input.
            lines.append(
                f'\t\t\t\t\t<{tag} Type="{spec.xml_type}" Caption="{escape(spec.caption)}" '
                f'Desc="{escape(spec.description)}" Alias="" Unit="{escape(spec.unit)}">'
                f"{float(value):.17g}</{tag}>"
            )
        lines.append("\t\t\t\t</DesignPoint_Pump>")
    lines.extend(
        [
            "\t\t\t</CFturboProject>",
            "\t\t</Updates>",
            '\t\t<BatchAction Type="Object" Name="Save" Desc="CFT file name of modified project">',
            f"\t\t\t<OutputFile>{escape(output_file)}</OutputFile>",
            "\t\t</BatchAction>",
            "\t\t<Output/>",
            "\t</CFturboBatchProject>",
            "</CFturboFile>",
            "",
        ]
    )
    return "\n".join(lines)


def parse_result(path: Path) -> dict[str, object]:
    """Read actual values from ``.cft-res`` and extract the Save action state."""
    root = ET.parse(path).getroot()
    save_action = None
    for action in root.findall(".//BatchAction"):
        if action.get("Name") == "Save":
            save_action = action
            break
    state = save_action.findtext("State") if save_action is not None else None
    values: dict[str, float] = {}
    for parent in root.findall(".//Updates//DesignPoint_Pump"):
        for child in parent:
            if child.tag in {"QFlow", "Head"} and child.text:
                values[child.tag] = float(child.text)
    return {"state": (state or "missing").strip(), "values": values}


def read_version(cft_path: Path) -> str:
    try:
        root = ET.parse(cft_path).getroot()
        version = root.get("Version") or "2026.2"
        parts = version.split(".")
        return ".".join(parts[:2])
    except (ET.ParseError, OSError) as exc:
        raise ValueError(f"not a readable CFturbo XML project: {cft_path}: {exc}") from exc


def parse_project_values(cft_path: Path) -> dict[str, object]:
    """Parse the saved project itself so verification does not trust only .cft-res."""
    try:
        root = ET.parse(cft_path).getroot()
    except (ET.ParseError, OSError) as exc:
        raise ValueError(f"not a readable CFturbo XML project: {cft_path}: {exc}") from exc
    if root.tag != "CFturboFile":
        raise ValueError(f"unexpected CFturbo project root element: {root.tag}")
    values: dict[str, float] = {}
    parents = root.findall(".//DesignPoint_Pump")
    if len(parents) != 1:
        raise ValueError("CFturbo project must contain exactly one DesignPoint_Pump")
    for child in parents[0]:
        if child.tag in {"QFlow", "Head"} and child.text:
            values[child.tag] = float(child.text)
    return {"version": root.get("Version"), "values": values}
