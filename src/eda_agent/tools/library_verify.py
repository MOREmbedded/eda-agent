# SPDX-License-Identifier: Apache-2.0
"""lib_verify_item: one read-only gate over a footprint or symbol that runs
every automatic house-rule check (eda_agent/library_verify.py) by rule id,
with the values from the workspace's rules files."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ..bridge import get_bridge


def _workspace(workspace: str) -> Optional[Path]:
    if workspace.strip():
        return Path(workspace.strip())
    here = Path.cwd()
    return here if (here / ".eda-agent").is_dir() else None


def load_rules(kind: str, workspace: Optional[Path], extra: Optional[list] = None):
    """Rules for a kind: the skills catalog's (generic, replaced by the
    workspace's own by id), plus ``extra`` (dicts, replacing by id). A
    check whose rule the workspace does not have does not run. Only when
    there is no skills catalog at all do the built-in checks run with
    their default values. Returns (rules, source)."""
    from ..library_verify import as_rules, default_rules
    rules: dict[str, Any] = {}
    source = "built-in defaults"
    try:
        from .. import skills_catalog as sc
    except ImportError:  # the catalog arrives with the skills rules format
        sc = None
    if sc is not None:
        try:
            skills, _cats = sc.load_all(str(workspace) if workspace else None)
            for wanted in (kind, "model3d") if kind == "footprint" else (kind,):
                for r in as_rules(sc.query_rules(skills, applies_to=wanted)):
                    rules[r.id] = r
            source = "skills rules" + (f" + {workspace}" if workspace else "")
        except (OSError, ValueError) as exc:
            source = f"built-in defaults (rules not read: {exc})"
    if sc is None:  # no rules files to read: the built-in checks, default values
        for r in default_rules(kind):
            rules.setdefault(r.id, r)
    for r in as_rules(extra or []):
        rules[r.id] = r
    return list(rules.values()), source


async def footprint_snapshot(bridge, name: str, library_path: str) -> dict:
    from ..library_verify import name_layers
    from .rows import _scope_wire, decode_reply, field_types, rows_as_dicts
    prims = await bridge.send_command_async(
        "library.get_footprint_primitives",
        {"footprint_name": name, "library_path": library_path})
    pads = await bridge.send_command_async(
        "library.get_pad_geometry", {"footprint_name": name, "library_path": library_path})
    types = await field_types(bridge, "pcblib", "text")
    params = {"doc": "pcblib", "kind": "text", "layer": "", "where": "",
              "fields": "text,layer,multiline,justification,x,y,height,stroke_width,font_name,"
                        "text_kind,rotation,font_id,mirrored",
              "offset": "0", "limit": "0",
              "library_path": library_path, **_scope_wire({"footprint": name}, "mm")}
    texts = decode_reply(await bridge.send_command_async("rows.read_rows", params), types, "mm")
    snap = {"primitives": prims if isinstance(prims, dict) else {},
            "pads": (pads or {}).get("pads") if isinstance(pads, dict) else [],
            "text_rows": rows_as_dicts(texts) if isinstance(texts, dict) else []}
    return name_layers(snap, await _mech_layers(bridge, library_path))


async def _mech_layers(bridge, library_path: str) -> list[dict]:
    """The library's mechanical layers with the names it gives them, []
    when they cannot be read (a check then says it does not know)."""
    try:
        reply = await bridge.send_command_async(
            "library.get_mech_layers", {"library_path": library_path} if library_path else {})
    except Exception:  # noqa: BLE001  the checks work without the names
        return []
    layers = reply.get("layers") if isinstance(reply, dict) else None
    return [m for m in layers or [] if isinstance(m, dict)]


async def symbol_snapshot(bridge, name: str, library_path: str,
                          graphics: bool = True) -> dict:
    from .rows import _scope_wire, decode_reply, field_types, rows_as_dicts
    types = await field_types(bridge, "schlib", "pin")
    params = {"doc": "schlib", "kind": "pin", "layer": "", "where": "",
              "fields": "designator,name,x,y,length,orientation,electrical,description,color,part,"
                        "functions",
              "offset": "0", "limit": "0", "library_path": library_path,
              **_scope_wire({"symbol": name}, "mil")}
    reply = decode_reply(await bridge.send_command_async("rows.read_rows", params), types, "mil")
    snap: dict[str, Any] = {"pins": rows_as_dicts(reply) if isinstance(reply, dict) else []}
    if graphics:
        snap.update(await symbol_graphics(bridge, name, library_path))
    return snap


#: The drawing a symbol overlap check needs, per kind.
_GRAPHIC_FIELDS = {"rectangles": ("rectangle", "part,mode,x1,y1,x2,y2"),
                   "texts": ("text", "part,mode,x,y,text")}


async def symbol_graphics(bridge, name: str, library_path: str) -> dict:
    """The rectangles and texts of a symbol (every part), for the overlap
    check. A kind the bridge could not read is left out, and the check
    then says it was not read."""
    from .rows import _scope_wire, decode_reply, field_types, rows_as_dicts
    out: dict[str, Any] = {}
    for key, (kind, fields) in _GRAPHIC_FIELDS.items():
        try:
            types = await field_types(bridge, "schlib", kind)
            params = {"doc": "schlib", "kind": kind, "layer": "", "where": "",
                      "fields": fields, "offset": "0", "limit": "0",
                      "library_path": library_path, **_scope_wire({"symbol": name}, "mil")}
            reply = decode_reply(await bridge.send_command_async("rows.read_rows", params),
                                 types, "mil")
        except Exception:  # noqa: BLE001  an older script without the kind
            continue
        if isinstance(reply, dict) and not reply.get("error"):
            out[key] = rows_as_dicts(reply)
    return out


def gate_verdicts(report: dict) -> dict[str, str]:
    """The automatic results as rule-gate verdicts: "pass" or "fail: why".
    Unknown results are left out, so the gate still asks for them."""
    out = {}
    for r in report.get("results") or []:
        if r["status"] == "pass":
            out[r["rule"]] = "pass"
        elif r["status"] == "fail":
            out[r["rule"]] = "fail: " + r["message"]
    return out


def register_library_verify_tools(mcp) -> None:

    @mcp.tool()
    async def lib_verify_item(kind: str, name: str, library_path: str = "",
                              pin_table: Optional[list[dict[str, Any]]] = None,
                              rules: Optional[list[dict[str, Any]]] = None,
                              workspace: str = "",
                              answers: Optional[dict[str, str]] = None) -> dict[str, Any]:
        """The gate before a footprint or symbol is shown to anyone: every
        house rule with an automatic check, in one read-only call.

        Rules come from the skills rules files (generic, replaced by the
        workspace's own rule of the same id) and carry their values in
        ``params``; a check whose rule the workspace lacks does not run.
        Footprint checks: footprint.designator-string (one
        .Designator, String not Frame, centred on x_mm/y_mm, on ``layer``,
        its Location worked out from the text's corner, which is all
        Altium's API gives),
        footprint.silk-not-on-pads (real silk-to-copper gap, rotated pads),
        footprint.mm-on-grid, footprint.pin1-assembly-marker (filled
        triangle + circle on the assembly layer), footprint.silk-pin1-dot,
        model3d.linked. Symbol checks: symbol.pin-description,
        symbol.pin-color, symbol.pin-length, symbol.pins-on-grid,
        symbol.pins-match-table (with ``pin_table``). Rules without a check
        come back under ``manual``. Run lib_check_pcblib (Component Rule
        Check) as well for footprints.

        Args:
            kind: "footprint" or "symbol".
            name: The footprint or symbol name in the open library.
            library_path: The .PcbLib / .SchLib; default the focused one.
            pin_table: For symbols, the pinout to compare with:
                [{"number": "A1", "name": "VDD"}, ...] (from a pinout file
                or lib_read_pin_table).
            rules: Extra rules or overrides by id: [{"id": ..., "severity":
                ..., "params": {...}}].
            workspace: Workspace folder whose .eda-agent/skills rules apply;
                default the current folder when it is a workspace.
            answers: Your own verdicts for the manual rules, by rule id:
                "pass", "fail: why" or "n/a: why". Together with the
                automatic results they go to the rules gate, which clears
                the item only when every "must" rule is answered and none
                failed (``gate`` in the reply).

        Returns:
            {verdict pass/warn/fail, summary, results [{rule, severity,
            status pass/fail/unknown, message, details}], manual, rules_from}
        """
        from ..library_verify import verify
        kind = (kind or "").strip().lower()
        if kind not in ("footprint", "symbol"):
            return {"ok": False, "reason": "kind is footprint or symbol"}
        if not (name or "").strip():
            return {"ok": False, "reason": "name the footprint or symbol"}
        bridge = get_bridge()
        if kind == "footprint":
            snapshot = await footprint_snapshot(bridge, name, library_path)
        else:
            snapshot = await symbol_snapshot(bridge, name, library_path)
            if pin_table:
                snapshot["pin_table"] = pin_table
        found, source = load_rules(kind, _workspace(workspace), rules)
        report = verify(kind, snapshot, found)
        machine = gate_verdicts(report)
        # A typed answer fills in the manual rules; it never replaces what
        # an automatic check found.
        verdicts = {k: str(v) for k, v in (answers or {}).items()}
        verdicts.update(machine)
        answer = {"ok": True, "name": name, "rules_from": source, **report,
                  "verdicts": verdicts}
        try:
            from .. import rules_gate
        except ImportError:
            return answer
        answer["gate"] = rules_gate.check_results(kind, name, verdicts, machine=machine)
        return answer


__all__ = ["register_library_verify_tools", "load_rules", "gate_verdicts", "footprint_snapshot",
           "symbol_snapshot", "symbol_graphics"]
