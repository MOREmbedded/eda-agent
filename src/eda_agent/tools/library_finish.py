# SPDX-License-Identifier: Apache-2.0
"""lib_finish_footprint / lib_finish_symbol: the house markings on a new
library item in one call, copied from a reference item, then the gate
(lib_verify_item's checks) run again on the result. A dry run by default;
nothing is ever saved."""
from __future__ import annotations

from typing import Any, Optional

from ..bridge import get_bridge
from ..units import format_length
from .library_verify import _workspace, footprint_snapshot, load_rules, symbol_snapshot


def _mm(value: float) -> str:
    return format_length(float(value))


async def _apply_footprint(bridge, name: str, library_path: str,
                           actions: list[dict]) -> list[dict]:
    """Each action as one bridge write; every reply kept, stopping at the
    first refusal so nothing builds on a half-done step."""
    from .library import _regions_payload
    done: list[dict] = []
    for act in actions:
        op = act["op"]
        if op == "delete_text":
            delete = {"footprint_name": name, "text": act["text"], "confirm": "true",
                      "library_path": library_path}
            reply = await bridge.send_command_async("library.delete_footprint_primitives",
                                                    delete)
        elif op == "add_text":
            text = {"text": act["text"], "x": _mm(act["x"]), "y": _mm(act["y"]),
                    "size": _mm(act["size"]),
                    "width": _mm(act.get("width") or act["size"] / 10),
                    "rotation": 0, "layer": act["layer"], "units": "mm",
                    "justification": act.get("justification", "center"),
                    "component_name": name, "library_path": library_path,
                    "single_line": "true" if act.get("single_line") else "",
                    "font_name": act.get("font_name") or "",
                    "use_ttfont": "true" if act.get("font_name") else ""}
            reply = await bridge.send_command_async("library.add_footprint_text", text)
        elif op == "add_region":
            payload, problems = _regions_payload([{"layer": act["layer"],
                                                   "points": act["points"]}])
            if problems:
                done.append({"action": act, "reply": {"success": False, "error": problems}})
                break
            reply = await bridge.send_command_async(
                "library.add_footprint_regions",
                {"regions": payload, "footprint_name": name, "units": "mm"})
        elif op == "add_arc":
            reply = await bridge.send_command_async(
                "library.add_footprint_arc",
                {"x_center": _mm(act["x"]), "y_center": _mm(act["y"]), "radius": _mm(act["r"]),
                 "start_angle": 0, "end_angle": 360, "width": _mm(act["width"]),
                 "layer": act["layer"], "footprint_name": name, "units": "mm"})
        else:
            reply = {"success": False, "error": f"unknown op {op}"}
        done.append({"action": act, "reply": reply})
        if not isinstance(reply, dict) or reply.get("success") is False or reply.get("ok") is False \
                or reply.get("error"):
            break
    return done


def _gate(kind: str, name: str, report: dict) -> Optional[dict]:
    try:
        from .. import rules_gate
    except ImportError:
        return None
    from .library_verify import gate_verdicts
    machine = gate_verdicts(report)
    return rules_gate.check_results(kind, name, machine, machine=machine)


def register_library_finish_tools(mcp) -> None:

    @mcp.tool()
    async def lib_finish_footprint(footprint_name: str, reference: str = "",
                                   library_path: str = "", reference_library: str = "",
                                   rules: Optional[list[dict[str, Any]]] = None,
                                   workspace: str = "", dry_run: bool = True) -> dict[str, Any]:
        """Put the house markings on a footprint in one call, the way a
        reviewed footprint already has them, then check the result.

        Steps, each only where the gate finds it missing or wrong:
        ``.Designator`` (every one removed, one String placed centred on the
        rule's x_mm/y_mm on the rule's layer, height, stroke and font from
        the rule or the reference); pin-1 assembly marks (the reference's
        filled triangle and circle, kept relative to its pin-1 corner of
        the assembly outline and placed at this footprint's pin-1 corner,
        mirrored when pin 1 sits in another corner); silk pin-1 dot (the
        reference's, beside pad 1, refused when it would come nearer a pad
        than footprint.silk-not-on-pads allows). Anything it cannot plan
        from the rules or the reference is in ``steps`` as ``manual`` with
        the reason; nothing is guessed. Never saves.

        Args:
            footprint_name: The footprint to finish, in the open PcbLib.
            reference: A reviewed footprint to copy the marks from (the one
                lib_plan_part names as the sibling's footprint is a good
                choice). Empty: only the rule values are used.
            library_path: The .PcbLib; default the focused one.
            reference_library: The reference's .PcbLib; default the same.
            rules: Extra rules or overrides by id, as in lib_verify_item.
            workspace: Workspace whose skills rules apply.
            dry_run: Return the plan only (default True).

        Returns:
            ``{plan: {actions, steps, before}, applied, after}``; ``after``
            is the gate's verdict on the written footprint, with
            ``gate`` when the rules gate is installed.
        """
        from ..library_finish import plan_footprint
        from ..library_verify import verify
        if not footprint_name.strip():
            return {"ok": False, "reason": "footprint_name is required"}
        bridge = get_bridge()
        target = await footprint_snapshot(bridge, footprint_name, library_path)
        ref = (await footprint_snapshot(bridge, reference, reference_library or library_path)
               if reference.strip() else None)
        found, source = load_rules("footprint", _workspace(workspace), rules)
        plan = plan_footprint(target, ref, found, footprint_name)
        answer: dict[str, Any] = {"ok": True, "footprint": footprint_name, "reference": reference,
                                  "rules_from": source, "dry_run": dry_run, "plan": plan}
        if dry_run or not plan["actions"]:
            return answer
        applied = await _apply_footprint(bridge, footprint_name, library_path, plan["actions"])
        answer["applied"] = applied
        answer["complete"] = len(applied) == len(plan["actions"]) and not any(
            isinstance(a["reply"], dict) and (a["reply"].get("success") is False
                                              or a["reply"].get("error")) for a in applied)
        after = verify("footprint", await footprint_snapshot(bridge, footprint_name, library_path),
                       found)
        answer["after"] = after
        gate = _gate("footprint", footprint_name, after)
        if gate is not None:
            answer["gate"] = gate
        answer["note"] = "Not saved. Look it over; the save stays with you."
        return answer

    @mcp.tool()
    async def lib_finish_symbol(symbol_name: str, pin_table: Optional[list[dict[str, Any]]] = None,
                                library_path: str = "",
                                rules: Optional[list[dict[str, Any]]] = None,
                                workspace: str = "", dry_run: bool = True) -> dict[str, Any]:
        """Fill a symbol's pins in one call: the datasheet description (and
        alternate functions) of every pin that has none, from ``pin_table``,
        and the rule's pin colour. Then check the result. Pins are never
        moved or resized here: length and grid findings come back as
        ``manual``. Never saves.

        Args:
            symbol_name: The symbol in the open SchLib.
            pin_table: [{"number": "A1", "name": "VDD", "description": ...,
                "functions": [...]}, ...] (part_get_pinout with functions,
                or lib_read_pin_table).
            library_path: The .SchLib; default the focused one.
            rules: Extra rules or overrides by id, as in lib_verify_item.
            workspace: Workspace whose skills rules apply.
            dry_run: Return the plan only (default True).

        Returns:
            ``{plan: {rows, steps, before}, written, after}``.
        """
        from ..library_finish import plan_symbol
        from ..library_verify import verify
        from .rows import (check_rows, decode_reply, join_rows, kind_entry, types_of,
                           wire_rows)
        if not symbol_name.strip():
            return {"ok": False, "reason": "symbol_name is required"}
        bridge = get_bridge()
        snap = await symbol_snapshot(bridge, symbol_name, library_path)
        if pin_table:
            snap["pin_table"] = pin_table
        found, source = load_rules("symbol", _workspace(workspace), rules)
        plan = plan_symbol(snap, found, pin_table, symbol_name)
        answer: dict[str, Any] = {"ok": True, "symbol": symbol_name, "rules_from": source,
                                  "dry_run": dry_run, "plan": plan}
        if dry_run or not plan["rows"]:
            return answer
        entry = await kind_entry(bridge, "schlib", "pin")
        types = types_of(entry)
        rows = [{**r, "?symbol": symbol_name} for r in plan["rows"]]
        wired = wire_rows(rows, types, "mil")
        code, problem = check_rows("schlib", "pin", wired, entry)
        if code:
            answer.update(ok=False, reason=f"{code}: {problem}")
            return answer
        reply = await bridge.send_command_async(
            "rows.write_rows", {"doc": "schlib", "kind": "pin", "rows": join_rows(wired),
                                "library_path": library_path})
        answer["written"] = decode_reply(reply, types, "mil") if isinstance(reply, dict) else reply
        after_snap = await symbol_snapshot(bridge, symbol_name, library_path)
        if pin_table:
            after_snap["pin_table"] = pin_table
        after = verify("symbol", after_snap, found)
        answer["after"] = after
        gate = _gate("symbol", symbol_name, after)
        if gate is not None:
            answer["gate"] = gate
        answer["note"] = "Not saved. Look it over; the save stays with you."
        return answer


__all__ = ["register_library_finish_tools"]
