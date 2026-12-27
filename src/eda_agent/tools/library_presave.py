# SPDX-License-Identifier: Apache-2.0
"""lib_presave_check: the last gate before the user saves a library item to
the server. Every automatic house rule (lib_verify_item's checks), overlaps,
the pins (pads) against the server copy, and the item's use in every Altium
365 project, in one read-only call that answers READY or BLOCKED.

lib_presave_baseline keeps an item's pins (pads) as they are right after it
was opened from the server, for the comparison when no server download is
possible (footprints, or a symbol not in the scanned library)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from ..bridge import get_bridge
from .library_verify import _workspace, footprint_snapshot, gate_verdicts, load_rules, \
    symbol_snapshot

#: The rules lib_presave_check always runs, whatever the workspace's rules
#: files say: they are the point of the call.
PRESAVE_RULES = {
    "symbol": ("symbol.no-overlaps", "symbol.used-pins-unchanged"),
    "footprint": ("footprint.no-overlaps", "footprint.used-pads-unchanged",
                  "footprint.silk-not-on-pads"),
}


def _items(kind: str, snapshot: dict) -> list[dict]:
    return snapshot.get("pins" if kind == "symbol" else "pads") or []


def _usage(item: str, workspace_url: str, database_dir: str, refresh: bool,
           max_seconds: int) -> dict:
    """The item's use in every project, from the where-used index; read
    again first (only projects that changed or are old) when ``refresh``."""
    from ..altium365 import Altium365Error, Altium365Session
    from ..altium365_library import resolve_target
    from ..altium365_where_used import scan_where_used, where_used
    from ..library_presave import usage_state
    try:
        url, db = resolve_target(workspace_url, database_dir)
    except Altium365Error as exc:
        return {"state": "unknown", "verdict": str(exc)}
    scan_note = ""
    if refresh:
        try:
            scan = scan_where_used(Altium365Session(), url, db, workers=4,
                                   max_seconds=max_seconds or None, max_age_hours=24.0)
            if not scan.get("complete", True):
                scan_note = ("the where-used refresh ran out of time after "
                             f"{max_seconds} s; call again: it continues where it stopped")
        except (Altium365Error, OSError) as exc:
            scan_note = f"the where-used index was not refreshed: {exc}"
    try:
        answer = where_used(db, [item])
    except Altium365Error as exc:
        return {"state": "unknown", "verdict": str(exc)}
    out = usage_state(answer)
    if scan_note:
        out["note"] = scan_note
        if out["state"] == "unused":
            out["state"] = "unknown"
            out["verdict"] = scan_note
    return out


def _server_copy(kind: str, item: str, revision: str, name: str, ws: Optional[Path],
                 workspace_url: str, database_dir: str) -> dict:
    """The server copy to compare with: for a symbol with an item id, its
    released revision downloaded from Altium 365; otherwise (a footprint,
    or when the download is not possible) the baseline lib_presave_baseline
    took when the item was opened."""
    from ..library_presave import fetch_server_symbol, load_baseline
    fetched: dict = {}
    if kind == "symbol" and item:
        from ..altium365 import Altium365Error, Altium365Session
        from ..altium365_library import resolve_target
        try:
            url, db = resolve_target(workspace_url, database_dir)
            session = Altium365Session()
            fetched = fetch_server_symbol(session, db, item, revision, symbol_name=name,
                                          workspace_url=session.permitted(url))
        except (Altium365Error, OSError, ValueError) as exc:
            fetched = {"why": f"the server copy could not be fetched: {exc}"}
        if fetched.get("pins") is not None:
            return fetched
    for key in [k for k in (item and revision and f"{item}-{revision}", item, name) if k]:
        found = load_baseline(ws, kind, key)
        if found:
            if fetched.get("why"):
                found["server_download"] = fetched["why"]
            return found
    if fetched.get("why"):
        return fetched
    if kind != "symbol":
        return {"why": "no baseline of this footprint: call lib_presave_baseline right after "
                       "opening it from the server, before any edit"}
    return {"why": "no item id (SYM-...) given or found in the library path, and no baseline"}


def presave_verdict(report: dict, gate: Optional[dict],
                    answers: Optional[dict[str, str]] = None) -> dict:
    """READY only when no automatic check failed, no MUST check stayed
    unknown (a typed answer may settle one, except for the rules only a
    check may pass) and the rules gate has every MUST rule answered; else
    BLOCKED with the reasons."""
    from ..library_verify import AUTOMATIC_ONLY
    typed = {k for k, v in (answers or {}).items()
             if k not in AUTOMATIC_ONLY and str(v).strip()}
    blockers = []
    for r in report.get("results") or []:
        if r["status"] == "fail":
            blockers.append(f"{r['rule']}: {r['message']}")
        elif r["status"] == "unknown" and r["severity"] == "must" and r["rule"] not in typed:
            blockers.append(f"{r['rule']} not checked: {r['message']}")
    if gate is not None and not gate.get("ok"):
        if gate.get("missing"):
            blockers.append("MUST rules not answered: " + ", ".join(gate["missing"]))
        for rid, why in (gate.get("failed") or {}).items():
            line = f"{rid}: {why}"
            if not any(b.startswith(rid + ":") for b in blockers):
                blockers.append(line)
        for key in ("malformed", "na_without_reason"):
            if gate.get(key):
                blockers.append(f"{key.replace('_', ' ')}: " + ", ".join(gate[key]))
    return {"ready": not blockers, "verdict": "READY" if not blockers else "BLOCKED",
            "blockers": blockers}


def register_library_presave_tools(mcp) -> None:

    @mcp.tool()
    async def lib_presave_baseline(kind: str, name: str, item: str = "",
                                   library_path: str = "", replace: bool = False
                                   ) -> dict[str, Any]:
        """Keep a library item's pins (symbol) or pads (footprint) as they
        are now, as the server copy lib_presave_check compares with. Call it
        right after opening the item from the server, before the first
        edit. Read-only in Altium; writes one file under
        <workspace>/.eda/presave-baselines/. A second call keeps the first
        baseline unless ``replace`` (only after reopening from the server).

        Args:
            kind: "symbol" or "footprint".
            name: The symbol or footprint name in the open library.
            item: The A365 item with its revision, e.g. "SYM-000132-2";
                default found in the library path.
            library_path: The .SchLib / .PcbLib; default the focused one.
            replace: Take a new baseline over an existing one.
        """
        from ..library_presave import find_item, save_baseline
        kind = (kind or "").strip().lower()
        if kind not in ("symbol", "footprint"):
            return {"ok": False, "reason": "kind is symbol or footprint"}
        ws = _workspace("") or _design_workspace()
        if ws is None:
            return {"ok": False, "reason": "no workspace (a folder with .eda-agent or .eda)"}
        found, rev = find_item(item, library_path, name)
        key = (found + (f"-{rev}" if rev else "")) if found else name
        bridge = get_bridge()
        if kind == "symbol":
            snap = await symbol_snapshot(bridge, name, library_path, graphics=False)
        else:
            snap = await footprint_snapshot(bridge, name, library_path)
        items = _items(kind, snap)
        if not items:
            return {"ok": False, "reason": f"no {'pins' if kind == 'symbol' else 'pads'} read "
                                           f"from {name}: is it the open item?"}
        return {"ok": True, "key": key, **save_baseline(ws, kind, key, items,
                                                       library_path=library_path,
                                                       replace=replace)}

    @mcp.tool()
    async def lib_presave_check(kind: str, name: str, item: str = "",
                                library_path: str = "",
                                pin_table: Optional[list[dict[str, Any]]] = None,
                                answers: Optional[dict[str, str]] = None,
                                rules: Optional[list[dict[str, Any]]] = None,
                                workspace: str = "", workspace_url: str = "",
                                database_dir: str = "", refresh_usage: bool = True,
                                usage_seconds: int = 540) -> dict[str, Any]:
        """The gate before an item goes to the user for Save to Server.
        Answers READY or BLOCKED; never hand over a BLOCKED item. Read-only:
        nothing in Altium or on the server changes.

        One call runs every automatic house rule of lib_verify_item, plus:
        symbol.no-overlaps (pins of one part ending at one point, touching,
        crossing or closer than the pin pitch, part zero counted in every
        part; pin ends inside a rectangle; text on a pin),
        footprint.no-overlaps (copper of different pads), silk on pads, and
        symbol.used-pins-unchanged / footprint.used-pads-unchanged: every
        pin (pad) against the server copy (position, side, length, part,
        hidden), allowed to differ only when altium365_where_used finds the
        item in no project or release of the workspace. The where-used index
        is refreshed first (projects changed or older than 24 h only).

        Args:
            kind: "symbol" or "footprint".
            name: The symbol or footprint name in the open library.
            item: The A365 item, e.g. "SYM-000132" or with revision
                "SYM-000132-2"; default found in the library path.
            library_path: The .SchLib / .PcbLib; default the focused one.
            pin_table: For symbols, the pinout (as lib_verify_item takes it).
            answers: Your verdicts for the rules without an automatic check:
                "pass", "fail: why" or "n/a: why", by rule id.
            rules: Extra rules or overrides by id.
            workspace: Workspace folder whose rules apply.
            workspace_url, database_dir: The A365 workspace and library
                database (default: the profile's).
            refresh_usage: Refresh the where-used index first.
            usage_seconds: Time budget for that refresh (default 540 s). The
                first refresh after a day or more reads every project again
                and can take longer; a second call continues where it
                stopped.

        Returns:
            {verdict READY/BLOCKED, ready, blockers, item, server (where the
            comparison came from), usage {state used/unused/unknown,
            projects, verdict}, results, manual, gate}
        """
        from ..library_presave import find_item
        from ..library_verify import as_rules, verify
        kind = (kind or "").strip().lower()
        if kind not in ("symbol", "footprint"):
            return {"ok": False, "reason": "kind is symbol or footprint"}
        if not (name or "").strip():
            return {"ok": False, "reason": "name the symbol or footprint"}
        found_item, revision = find_item(item, library_path, name)
        ws = _workspace(workspace) or _design_workspace()
        bridge = get_bridge()
        if kind == "symbol":
            snapshot = await symbol_snapshot(bridge, name, library_path)
            if pin_table:
                snapshot["pin_table"] = pin_table
        else:
            snapshot = await footprint_snapshot(bridge, name, library_path)
        server = await asyncio.to_thread(
            _server_copy, kind, found_item, revision, name, ws, workspace_url, database_dir)
        snapshot["server"] = server
        if found_item:
            snapshot["usage"] = await asyncio.to_thread(
                _usage, found_item, workspace_url, database_dir, refresh_usage, usage_seconds)
        else:
            snapshot["usage"] = {"state": "unknown",
                                 "verdict": "no item id (SYM-/PCC-) given or found"}
        found_rules, source = load_rules(kind, ws, rules)
        have = {r.id for r in found_rules}
        found_rules += as_rules([{"id": rid, "severity": "must"}
                                 for rid in PRESAVE_RULES[kind] if rid not in have])
        report = verify(kind, snapshot, found_rules)
        machine = gate_verdicts(report)
        verdicts = {k: str(v) for k, v in (answers or {}).items()}
        verdicts.update(machine)
        gate = None
        try:
            from .. import rules_gate
            gate = rules_gate.check_results(kind, found_item or name, verdicts, ws=ws,
                                            machine=machine)
        except ImportError:  # pragma: no cover
            pass
        verdict = presave_verdict(report, gate, answers)
        return {"ok": True, **verdict, "name": name, "item": found_item,
                "revision": revision,
                "server": {k: v for k, v in server.items() if k not in ("pins", "pads")},
                "usage": snapshot["usage"], "rules_from": source,
                "summary": report["summary"], "results": report["results"],
                "manual": report["manual"], "gate": gate}


def _design_workspace() -> Optional[Path]:
    try:
        from .. import rules_gate
        return rules_gate.workspace()
    except ImportError:  # pragma: no cover
        return None


__all__ = ["register_library_presave_tools", "presave_verdict", "PRESAVE_RULES"]
