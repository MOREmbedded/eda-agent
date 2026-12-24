# SPDX-License-Identifier: Apache-2.0
"""lib_open_library: a library in front with the house's drawing options set,
in one call.

Altium opens every library, and every item opened from a workspace, with
its own defaults, so units, grids and hidden pins are set again each time.
One tool per setting made that the most repeated sequence in library work.
The values are the profile's (document_settings.json); nothing is imposed
when it names none.
"""
from __future__ import annotations

from pathlib import PureWindowsPath
from typing import Any, Optional

from ..bridge import get_bridge
from ..units import MM_PER_MIL, format_length

#: Settings no script can reach (AD 26.12: Altium's scripting engine has no
#: name for them), with where the user finds them.
BY_HAND = {
    "symbol_show_comment_designator":
        "Tools > Document Options > Show Comment/Designator",
    "footprint_snap_distance_mm":
        "Properties > Library Options > Snap Options > Snap Distance",
    "footprint_axis_snap_range_mm":
        "Properties > Library Options > Snap Options > Axis Snap Range",
}


def library_kind(path: str) -> str:
    """"symbol" for a .SchLib, "footprint" for a .PcbLib, else ""."""
    suffix = PureWindowsPath(str(path)).suffix.lower()
    return {".schlib": "symbol", ".pcblib": "footprint"}.get(suffix, "")


def options_for(kind: str, settings: dict) -> dict[str, Any]:
    """The options ``settings`` (document_settings.json keys) holds for one
    kind of library, without the kind's prefix. A symbol library follows
    the schematic's units and grid, and a footprint library the board's
    units, where it has none of its own."""
    found = {k[len(kind) + 1:]: v for k, v in settings.items()
             if k.startswith(kind + "_") and v is not None}
    inherited = ({"units": "schematic_units", "snap_grid_mil": "schematic_snap_grid_mil",
                  "visible_grid_mil": "schematic_visible_grid_mil"}
                 if kind == "symbol" else {"units": "pcb_units"})
    for name, key in inherited.items():
        if name not in found and settings.get(key) is not None:
            found[name] = settings[key]
    return found


def commands_for(kind: str, options: dict) -> list[tuple[str, dict, dict]]:
    """(bridge command, its parameters, what its reply must read back) for
    the options that a script can set."""
    out: list[tuple[str, dict, dict]] = []
    units = options.get("units")
    if kind == "symbol":
        if units:
            metric = units in ("mm", "cm", "m", "auto_metric")
            out.append(("generic.set_sch_units", {"unit": units},
                        {"unit_system": "metric" if metric else "imperial"}))
        grid: dict[str, str] = {}
        want: dict[str, Any] = {}
        for key, name in (("snap_grid_mil", "snap_grid"), ("visible_grid_mil", "visible_grid")):
            if options.get(key):
                grid[name] = format_length(float(options[key]))
                grid[name + "_on"] = "true"
                want[name] = float(options[key])
                want[name + "_on"] = True
        if grid:
            out.append(("generic.set_grid", grid, want))
        if options.get("show_hidden_pins") is not None:
            show = bool(options["show_hidden_pins"])
            out.append(("library.show_hidden_pins", {"show": "true" if show else "false"},
                        {"show_hidden_pins": show}))
        return out
    if units:
        out.append(("pcb.board_options", {"display_unit": units}, {"display_unit": units}))
    grids: dict[str, str] = {}
    want = {}
    if options.get("snap_grid_mm"):
        mils = float(options["snap_grid_mm"]) / MM_PER_MIL
        grids.update(snap_x=repr(mils), snap_y=repr(mils))
        want.update(snap_x=mils, snap_y=mils)
    if units:
        grids.update(snap_unit=units, display_unit=units)
        want.update(snap_unit=units, display_unit=units)
    if grids:
        out.append(("pcb.set_grids", grids, want))
    return out


def differences(reply: Any, want: dict) -> list[str]:
    """What a reply does not read back as asked, named."""
    if not isinstance(reply, dict):
        return sorted(want)
    wrong = []
    for key, value in want.items():
        got = reply.get(key)
        if isinstance(value, bool) or isinstance(value, str):
            same = got == value
        else:
            try:
                same = abs(float(got) - value) < 0.001
            except (TypeError, ValueError):
                same = False
        if not same:
            wrong.append(f"{key}: wanted {value}, reads {got}")
    return wrong


def _profile_settings() -> dict:
    from .. import profile as profile_mod
    active = profile_mod.get_active_profile()
    return dict(active.document_settings or {}) if active else {}


async def _front_document(bridge) -> str:
    reply = await bridge.send_command_async("application.get_active_document", {})
    return str((reply or {}).get("file_path") or "") if isinstance(reply, dict) else ""


async def _open_one(bridge, path: str, settings: dict) -> dict[str, Any]:
    from ..bridge.exceptions import AltiumError
    from .library import _open_document

    kind = library_kind(path)
    if not kind:
        return {"library": path, "ok": False,
                "reason": "not a symbol or footprint library (.SchLib, .PcbLib)"}
    problem = await _open_document(bridge, path)
    if problem:
        return {"library": path, "ok": False, "reason": problem}
    options = options_for(kind, settings)
    wrong: list[str] = []
    done: dict[str, Any] = {}
    for command, params, want in commands_for(kind, options):
        try:
            reply = await bridge.send_command_async(command, params)
        except AltiumError as exc:
            wrong.append(f"{command}: {exc}")
            continue
        wrong += differences(reply, want)
        done.update({k: reply.get(k) for k in want} if isinstance(reply, dict) else {})
    if "snap_x" in done:  # Altium answers in mil; the option is in mm
        mils = done.pop("snap_x")
        done.pop("snap_y", None)
        done["snap_grid_mm"] = (round(float(mils) * MM_PER_MIL, 6)
                                if isinstance(mils, (int, float)) else mils)
    by_hand = [f"{where}: {options[key[len(kind) + 1:]]}" for key, where in BY_HAND.items()
               if key.startswith(kind + "_") and options.get(key[len(kind) + 1:]) is not None]
    answer: dict[str, Any] = {"library": path, "ok": not wrong, "kind": kind, "set": done}
    if wrong:
        answer["not_set"] = wrong
    if by_hand:
        answer["by_hand"] = by_hand
    return answer


def register_library_open_tools(mcp) -> None:

    @mcp.tool()
    async def lib_open_library(library_paths: Optional[list[str]] = None,
                               settings: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Bring symbol or footprint libraries to the front and set their
        drawing options, in one call: units, snap and visible grid, hidden
        pins. The first call for every library opened, a workspace item
        opened for editing included, instead of sch_set_units, obj_set_grid
        and pcb_set_grids one by one. Never saves.

        The options come from the active profile's document_settings.json
        (docs/PROFILES.md): symbol_units, symbol_snap_grid_mil,
        symbol_visible_grid_mil, symbol_show_hidden_pins,
        symbol_show_comment_designator, footprint_units,
        footprint_snap_grid_mm, footprint_snap_distance_mm,
        footprint_axis_snap_range_mm. Each one set is read back.

        Args:
            library_paths: Full paths of .SchLib / .PcbLib files, opened when
                they are not; the last one stays in front. Empty: the
                library in front.
            settings: Options for this call by the same names, over the
                profile's.

        Returns:
            ``libraries``: each with ``set`` (as read back), ``not_set``
            (what did not take, and why) and ``by_hand`` (options Altium
            gives scripts no way to set, with the menu they are in).
        """
        from ..profile import check_document_settings

        wanted = {**_profile_settings(), **(settings or {})}
        problems = check_document_settings(settings or {})
        if problems:
            return {"ok": False, "reason": problems[0].replace("document_settings.json",
                                                               "settings"),
                    "problems": problems}
        bridge = get_bridge()
        paths = [p for p in library_paths or [] if str(p).strip()]
        if not paths:
            front = await _front_document(bridge)
            if not library_kind(front):
                return {"ok": False, "reason": (
                    f"the document in front ({front or 'none'}) is not a library: "
                    "give library_paths")}
            paths = [front]
        done = [await _open_one(bridge, p, wanted) for p in paths]
        answer: dict[str, Any] = {"ok": all(d["ok"] for d in done), "libraries": done}
        if not any(options_for(k, wanted) for k in ("symbol", "footprint")):
            answer["note"] = ("the active profile sets no library options, so the libraries "
                              "were only opened: add symbol_* and footprint_* to its "
                              "document_settings.json, or pass settings")
        return answer
