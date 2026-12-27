# SPDX-License-Identifier: Apache-2.0
"""Power tree tools (``powertree`` package): the budget and block diagram
of a power section in every mode, and a first tree from the schematic.
Both change nothing in the design."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Optional

from ..bridge import get_bridge

__all__ = ["register_power_tree_tools"]


def _folder(named: str) -> Path:
    from ..config import get_config
    return Path(named) if named else Path(get_config().workspace_dir) / "power-trees"


def _short(x: Any) -> Any:
    """Six figures: enough to check by hand, short enough to read."""
    if isinstance(x, float):
        return float(f"{x:.6g}")
    if isinstance(x, dict):
        return {k: _short(v) for k, v in x.items()}
    return [_short(v) for v in x] if isinstance(x, list) else x


def _reply(result: dict[str, Any], parts_of: str) -> dict[str, Any]:
    """Totals of every mode, and part figures of the modes asked for."""
    out = {k: v for k, v in result.items() if k != "modes"}
    out["modes"] = {m: dict(body.get("totals") or {"solved": False})
                    for m, body in result["modes"].items()}
    shown = list(result["modes"]) if parts_of == "all" else [parts_of] if parts_of else []
    for m in shown:
        out["modes"][m]["parts"] = result["modes"][m].get("parts", [])
    return _short(out)


def _write_files(tree, result: dict[str, Any], folder: Path, png: bool,
                 ltp3: bool) -> dict[str, Any]:
    from ..pdn.ir_drop import safe_name
    from ..powertree.diagram import draw
    from ..powertree.ltp3 import write_ltp3
    from ..render.rasterize import rasterize_svg, size_svg_for_raster

    folder = folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{safe_name(tree.name)}_{time.strftime('%Y%m%d-%H%M%S')}"
    out: dict[str, Any] = {"diagrams": {}}
    for k, mode in enumerate(tree.modes, 1):
        svg, width, height = size_svg_for_raster(draw(tree, result, mode), 2000)
        path = folder / f"{stem}_{k}_{safe_name(mode)}.svg"
        path.write_text(svg, encoding="utf-8")
        files = {"svg": str(path)}
        if png:
            shot = rasterize_svg(str(path), width=width, height=height)
            if shot["ok"]:
                files["png"] = shot["png_path"]
            else:
                out["png_note"] = shot["reason"]
        out["diagrams"][mode] = files
    if ltp3:
        from ..powertree import TreeError
        try:
            out["ltpowerplanner"] = write_ltp3(tree, folder / f"{stem}.ltp3")
        except TreeError as exc:
            out["ltpowerplanner"] = {"error": str(exc)}
    return out


def register_power_tree_tools(mcp) -> None:

    @mcp.tool()
    async def design_calc_power_tree(
        tree: Optional[dict] = None,
        tree_path: str = "",
        tab: str = "",
        parts_of: str = "",
        write_files: bool = True,
        png: bool = True,
        ltpowerplanner: bool = True,
        out_dir: str = "",
    ) -> dict[str, Any]:
        """Power budget and block diagram of a supply, in every operating
        mode: typical and maximum current and power, minimum and maximum
        voltage of each rail, losses, efficiency, average power, battery
        life. Offline. Reads and writes LTpowerPlanner III files.

        Worst cases combine every load at its maximum with the source at
        its lowest (currents, low voltages) or highest (LDO loss). Checked:
        current limits with a margin, input range, LDO dropout, each load's
        supply window, junction temperature.

        Take ratings, efficiency and currents from datasheets. Never invent
        one: leave a load's current out and it is listed in unknown_loads.

        Args:
            tree: {name, ambient_c, margin_pct (20), modes, parts}. modes is
                a list, or {sleep: {share: 0.95}, ...} with parts of the
                time adding up to 1. Numbers take prefixes ("150m", "20u").
                Each part has id, kind and optionally part (its number);
                all but sources have from (the rail feeding it, or one per
                mode: {usb: VBUS, default: VBAT}) and off_in [modes].
                source: rail, v, v_min, v_max, i_max, r, capacity_ah.
                converter: rail, v_out, tol_pct, i_max, eff (percent, or
                points [[amps, percent], ...]), eff_tol (points off in the
                worst case), topology, iq, i_off, v_in_min, v_in_max,
                theta_ja, tj_max; or outputs [{rail, v_out, i_max, eff}].
                ldo: as converter with dropout, without eff.
                series (fuse, bead, switch, diode): rail, r, drop, i_max,
                p_max.
                load: i and i_max, or p and p_max, one value or one per
                mode ({sleep: "4u", default: "35m"}); v_min, v_max it needs.
            tree_path: instead of tree, a .yaml, .json or .ltp3 file.
            tab: the .ltp3 file's tab, by name or number; the first if empty.
            parts_of: also return every part's figures for this mode, or
                "all". sizing always has each regulator's worst case.
            write_files: write the diagram of every mode as SVG (and png),
                and an .ltp3 with two tabs per mode, typical and maximum.
            png: False writes the SVG only.
            ltpowerplanner: False writes no .ltp3.
            out_dir: folder for them; else power-trees in the workspace.
                sch_place_image puts a PNG on a schematic sheet.
        """
        from ..powertree import TreeError, load_tree, solve_tree
        from ..powertree.ltp3 import read_ltp3

        if bool(tree) == bool(tree_path):
            return {"ok": False, "error": "give tree or tree_path, one of them"}
        read_notes: list[str] = []
        out: dict[str, Any] = {"ok": True}
        try:
            if tree_path and Path(tree_path).suffix.lower() in (".ltp3", ".ltp3t"):
                got = read_ltp3(tree_path, tab)
                out.update(tab=got["tab"], tabs=got["tabs"], tree=got["tree"])
                read_notes, source = got["notes"], got["tree"]
            else:
                source = tree or tree_path
            known = load_tree(source)
            if parts_of and parts_of != "all" and parts_of not in known.modes:
                return {"ok": False, "error": f"no mode {parts_of!r}; the tree has "
                                              + ", ".join(known.modes)}
            result = await asyncio.to_thread(solve_tree, known)
        except (TreeError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        out.update(_reply(result, parts_of))
        out["notes"] = read_notes + out["notes"]
        if write_files:
            try:
                out["files"] = await asyncio.to_thread(
                    _write_files, known, result, _folder(out_dir), png, ltpowerplanner)
            except OSError as exc:
                out["files_error"] = str(exc)
        return out

    @mcp.tool()
    async def design_plan_power_tree(
        project_path: str = "",
        out_path: str = "",
    ) -> dict[str, Any]:
        """A first power tree from the open project's schematic, for
        design_calc_power_tree. Reads the compiled netlist; changes nothing.

        Finds the regulators by pin name, follows a switcher's inductor to
        its rail, fuses and beads in series, and the chips on each rail.
        Voltages come from rail names. A schematic holds no currents, so
        to_fill lists what to take from the datasheets. Recognition is by
        name: check the tree against the schematic before relying on it.

        Args:
            project_path: the .PrjPcb; the active project if empty.
            out_path: also write the tree here as YAML, to fill in. An
                existing file is not overwritten.
        """
        from ..powertree.draft import draft_tree

        scope: dict[str, Any] = {"limit": "0"}
        if project_path:
            scope["project_path"] = project_path
        target = Path(out_path) if out_path else None
        if target and target.exists():
            return {"ok": False, "error": f"{target} exists; name a new file"}
        bridge = get_bridge()
        nets = await bridge.send_command_async("project.get_nets", scope, timeout=300.0)
        bom = await bridge.send_command_async(
            "project.get_bom", {**scope, "limit": "100000"}, timeout=300.0)
        pins = nets.get("pins") if isinstance(nets, dict) else None
        if not pins:
            return {"ok": False, "error": "Altium returned no pins for this project",
                    "reply": nets if isinstance(nets, dict) else str(nets)}
        parts = (bom or {}).get("components", []) if isinstance(bom, dict) else []
        out = {"ok": True, **draft_tree(pins, parts, Path(project_path).stem or "Power tree")}
        if not any(p["kind"] in ("converter", "ldo") for p in out["tree"]["parts"]):
            out["notes"].insert(0, "no regulator was recognised by its pin names")
        if target:
            import yaml
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(yaml.safe_dump(out["tree"], sort_keys=False, width=100),
                                  encoding="utf-8")
                out["file"] = str(target)
            except OSError as exc:
                out["file_error"] = str(exc)
        return out
