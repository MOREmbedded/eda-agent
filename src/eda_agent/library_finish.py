# SPDX-License-Identifier: Apache-2.0
"""One-call finishing recipes for a library item: the house markings a new
footprint or symbol needs, copied from an item the library already has.

Nothing here is invented. The pin-1 marks (filled triangle and circle on the
assembly layer, the silk dot) and the ``.Designator`` style are read from a
REFERENCE footprint that already passed review, expressed relative to its
pin-1 corner, and placed the same way on the new footprint. The rule values
(layer, sizes) come from the skills rules when they are there; the reference
supplies the rest. A step that cannot be planned from either is returned as
``manual`` with the reason, never guessed.

This module only PLANS (pure functions over the read tools' output, all in
mm). tools/library_finish.py reads the snapshots, applies the plan and runs
the gate (library_verify) again on the result.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Optional

from .library_verify import (
    FAIL, PASS, UNKNOWN, Rule, Shape, _f, _is_silk, _on_layer, _pad_shape, _params, gap, verify,
)

DESIGNATOR = ".Designator"

# --- reading a snapshot ---------------------------------------------------------


def _rule(rules: Iterable[Rule], rule_id: str) -> Optional[Rule]:
    for r in rules or []:
        if r.id == rule_id:
            return r
    return None


def pin1_pad(pads: list[dict]) -> Optional[dict]:
    """Pad 1 (or A1 on a grid array); None when the footprint has neither."""
    by_name = {str(p.get("name") or "").strip().upper(): p for p in pads or []}
    for name in ("1", "A1"):
        if name in by_name:
            return by_name[name]
    return None


def _pad_xy(pad: dict) -> Optional[tuple[float, float]]:
    x = _f(pad.get("copper_x_mm", pad.get("x_mm")))
    y = _f(pad.get("copper_y_mm", pad.get("y_mm")))
    return None if x is None or y is None else (x, y)


def _is_full_circle(arc: dict) -> bool:
    start, end = _f(arc.get("start")) or 0.0, _f(arc.get("end"))
    end = 360.0 if end is None else end
    return abs(((end - start) % 360.0)) < 1e-6 and _f(arc.get("r")) is not None


def outline_box(prims: dict, layer: str) -> Optional[tuple[float, float, float, float]]:
    """The box round the tracks and arcs drawn on ``layer`` (the assembly
    outline), leaving out full circles (the pin-1 circle sits inside)."""
    xs: list[float] = []
    ys: list[float] = []
    for t in prims.get("tracks") or []:
        if _on_layer(t, layer):
            for k in ("x1", "x2"):
                if _f(t.get(k)) is not None:
                    xs.append(float(t[k]))
            for k in ("y1", "y2"):
                if _f(t.get(k)) is not None:
                    ys.append(float(t[k]))
    for a in prims.get("arcs") or []:
        if _on_layer(a, layer) and not _is_full_circle(a):
            xc, yc, r = _f(a.get("xc")), _f(a.get("yc")), _f(a.get("r"))
            if None not in (xc, yc, r):
                xs += [xc - r, xc + r]
                ys += [yc - r, yc + r]
    if len(xs) < 2 or len(ys) < 2 or max(xs) - min(xs) <= 0 or max(ys) - min(ys) <= 0:
        return None
    return min(xs), min(ys), max(xs), max(ys)


class Frame:
    """A corner and the two directions pointing into the part from it, so a
    mark kept as (along x, along y) from one footprint's pin-1 corner lands
    in the same place on another whose pin 1 sits in another corner."""

    def __init__(self, x: float, y: float, sx: int, sy: int):
        self.x, self.y, self.sx, self.sy = x, y, sx, sy

    @property
    def mirrored(self) -> bool:
        return self.sx * self.sy < 0

    def local(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.x) * self.sx, (y - self.y) * self.sy

    def world(self, u: float, v: float) -> tuple[float, float]:
        return self.x + u * self.sx, self.y + v * self.sy


def corner_frame(box: tuple[float, float, float, float], near: tuple[float, float],
                 tie: tuple[int, int] = (1, 1)) -> Frame:
    """The box corner nearest ``near`` (pin 1), with inward directions.
    Pin 1 halfway along an axis (pad 1 of a two-pad part sits on the
    centre line) does not pick a side there: ``tie`` does (+1 = left /
    bottom), taken from where the reference put its marks."""
    x1, y1, x2, y2 = box
    eps = 1e-3
    dx = abs(near[0] - x1) - abs(near[0] - x2)
    dy = abs(near[1] - y1) - abs(near[1] - y2)
    left = tie[0] > 0 if abs(dx) < eps else dx < 0
    bottom = tie[1] > 0 if abs(dy) < eps else dy < 0
    return Frame(x1 if left else x2, y1 if bottom else y2,
                 1 if left else -1, 1 if bottom else -1)


def pad_frame(pad_xy: tuple[float, float], centre: tuple[float, float]) -> Frame:
    """At pin 1's centre, directions pointing AWAY from the part's centre
    (a silk dot outside pin 1 stays outside)."""
    sx = 1 if pad_xy[0] >= centre[0] - 1e-9 else -1
    sy = 1 if pad_xy[1] >= centre[1] - 1e-9 else -1
    return Frame(pad_xy[0], pad_xy[1], sx, sy)


def _pads_centre(pads: list[dict]) -> Optional[tuple[float, float]]:
    pts = [p for p in (_pad_xy(pad) for pad in pads or []) if p]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def _designators(snap: dict) -> list[dict]:
    rows = [r for r in snap.get("text_rows") or []
            if str(r.get("text", "")).strip().lower() == DESIGNATOR.lower()]
    if rows:
        return rows
    return [t for t in (snap.get("primitives") or {}).get("texts") or []
            if str(t.get("text", "")).strip().lower() == DESIGNATOR.lower()]


# --- the marks a reference carries ----------------------------------------------


def reference_marks(ref: dict, assembly_layer: str) -> dict[str, Any]:
    """The pin-1 marks of a reference footprint, relative to its pin-1
    corner (assembly marks) or its pin-1 pad (silk dot), plus its
    designator style. Missing parts come back as None with a reason."""
    prims = ref.get("primitives") or {}
    pads = ref.get("pads") or []
    out: dict[str, Any] = {"regions": [], "circles": [], "silk_dots": [],
                           "designator": None, "problems": []}
    p1 = pin1_pad(pads)
    p1xy = _pad_xy(p1) if p1 else None
    if p1xy is None:
        out["problems"].append("reference has no pad 1 / A1")
        return out
    box = outline_box(prims, assembly_layer) if assembly_layer else None
    if assembly_layer and box is None:
        out["problems"].append(f"reference has no outline on {assembly_layer}")
    if box is not None:
        # Where the marks are decides a side pin 1 leaves open.
        spots = [((float(r["x1"]) + float(r["x2"])) / 2, (float(r["y1"]) + float(r["y2"])) / 2)
                 for r in prims.get("regions") or []
                 if _on_layer(r, assembly_layer) and None not in
                 (_f(r.get("x1")), _f(r.get("x2")), _f(r.get("y1")), _f(r.get("y2")))]
        spots += [(float(a["xc"]), float(a["yc"])) for a in prims.get("arcs") or []
                  if _on_layer(a, assembly_layer) and _is_full_circle(a)]
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        tie = (1, 1)
        if spots:
            mx = sum(p[0] for p in spots) / len(spots)
            my = sum(p[1] for p in spots) / len(spots)
            tie = (1 if mx <= cx else -1, 1 if my <= cy else -1)
        out["tie"] = tie
        frame = corner_frame(box, p1xy, tie)
        reach = 0.5 * min(box[2] - box[0], box[3] - box[1])
        for r in prims.get("regions") or []:
            pts = r.get("shape_mm")
            if not (_on_layer(r, assembly_layer) and isinstance(pts, list) and 3 <= len(pts) <= 4):
                continue
            local = []
            for p in pts:
                u, v = frame.local(float(p[0]), float(p[1]))
                # Arc sweeps kept as seen from an unmirrored corner.
                sweep = float(p[2]) if len(p) > 2 and p[2] else 0.0
                local.append([u, v, -sweep if frame.mirrored else sweep] if sweep else [u, v])
            if all(-1e-6 <= q[0] <= reach and -1e-6 <= q[1] <= reach for q in local):
                out["regions"].append({"points": local, "area": r.get("area")})
        for a in prims.get("arcs") or []:
            if _on_layer(a, assembly_layer) and _is_full_circle(a):
                u, v = frame.local(float(a["xc"]), float(a["yc"]))
                if -1e-6 <= u <= reach and -1e-6 <= v <= reach:
                    out["circles"].append({"u": u, "v": v, "r": float(a["r"]),
                                           "width": _f(a.get("width")) or 0.0})
    centre = _pads_centre(pads)
    if centre is not None:
        pf = pad_frame(p1xy, centre)
        for a in prims.get("arcs") or []:
            if _is_silk(a) and _is_full_circle(a):
                u, v = pf.local(float(a["xc"]), float(a["yc"]))
                out["silk_dots"].append({"u": u, "v": v, "r": float(a["r"]),
                                         "width": _f(a.get("width")) or 0.0,
                                         "layer": a.get("layer")})
    des = _designators(ref)
    if des:
        d = des[0]
        out["designator"] = {k: d.get(k) for k in
                             ("layer", "height", "size", "stroke_width", "font_name",
                              "text_kind", "rotation") if d.get(k) not in (None, "")}
    return out


# --- planning ---------------------------------------------------------------------


def _step(name: str, status: str, why: str, **extra: Any) -> dict:
    return {"step": name, "status": status, "why": why, **extra}


def plan_footprint(target: dict, reference: Optional[dict], rules: list[Rule],
                   footprint: str = "") -> dict[str, Any]:
    """What lib_finish_footprint would do to ``target``.

    Returns ``{actions, steps, before}``: ``actions`` are the writes in
    order (``delete_text``, ``add_text``, ``add_region``, ``add_arc``),
    ``steps`` say per rule whether it already passes, is planned, or is
    ``manual`` and why, ``before`` is the gate's verdict now."""
    before = verify("footprint", target, rules)
    status = {r["rule"]: r for r in before["results"]}
    actions: list[dict] = []
    steps: list[dict] = []
    ref = reference or {}

    des_rule = _rule(rules, "footprint.designator-string")
    p1_rule = _rule(rules, "footprint.pin1-assembly-marker")
    dot_rule = _rule(rules, "footprint.silk-pin1-dot")
    assembly = str(_params(p1_rule).get("layer") or "") if p1_rule else ""
    marks = reference_marks(ref, assembly) if reference else None

    pads = target.get("pads") or []
    p1 = pin1_pad(pads)
    p1xy = _pad_xy(p1) if p1 else None
    prims = target.get("primitives") or {}

    # 1. .Designator: one String, centred on the origin, on the rule's layer.
    if des_rule is not None:
        res = status.get(des_rule.id, {})
        if res.get("status") == PASS:
            steps.append(_step("designator", "ok", res.get("message", "")))
        elif res.get("status") == UNKNOWN and _designators(target):
            # Not known to be wrong: one placed by hand is not replaced.
            steps.append(_step("designator", "manual", "the .Designator there was left alone: "
                               + res.get("message", "")))
        else:
            p = _params(des_rule)
            style = dict((marks or {}).get("designator") or {})
            layer = str(p.get("layer") or style.get("layer") or "")
            height = _f(p.get("height_mm")) or _f(style.get("height")) or _f(style.get("size"))
            stroke = (_f(p.get("stroke_width_mm")) or _f(p.get("stroke_mm"))
                      or _f(style.get("stroke_width")))
            # A stroke text carries a TrueType name too ("Arial"), unused.
            font = str(p.get("font") or (style.get("font_name") if _f(style.get("text_kind"))
                                         else "") or "")
            if font.strip().lower() in ("stroke", "default"):
                font = ""
            missing = [n for n, v in (("layer", layer), ("height", height)) if not v]
            if missing:
                steps.append(_step("designator", "manual",
                                   "no " + " or ".join(missing) + " for .Designator in the rule "
                                   "or the reference footprint"))
            else:
                actions.append({"op": "delete_text", "text": DESIGNATOR})
                act = {"op": "add_text", "text": DESIGNATOR, "x": float(p.get("x_mm", 0.0)),
                       "y": float(p.get("y_mm", 0.0)), "layer": layer, "size": height,
                       "justification": "center",
                       "single_line": str(p.get("text_kind") or "string").lower() == "string"}
                if stroke:
                    act["width"] = stroke
                if font:
                    act["font_name"] = font
                actions.append(act)
                steps.append(_step("designator", "planned",
                                   res.get("message", "") + " -> every .Designator removed, one "
                                   f"placed on {layer} at ({act['x']}, {act['y']}) mm"))

    # 2. Pin-1 assembly marks: the reference's triangle and circle.
    if p1_rule is not None:
        res = status.get(p1_rule.id, {})
        if res.get("status") == PASS:
            steps.append(_step("pin1-assembly", "ok", res.get("message", "")))
        elif not assembly:
            steps.append(_step("pin1-assembly", "manual", "the rule names no layer"))
        elif marks is None:
            steps.append(_step("pin1-assembly", "manual", "no reference footprint to copy from"))
        elif p1xy is None:
            steps.append(_step("pin1-assembly", "manual", "the footprint has no pad 1 / A1"))
        else:
            box = outline_box(prims, assembly)
            if box is None:
                steps.append(_step("pin1-assembly", "manual",
                                   f"no outline on {assembly} to place the marks against "
                                   "(draw it first: lib_redraw_assembly)"))
            elif not marks["regions"] and not marks["circles"]:
                steps.append(_step("pin1-assembly", "manual",
                                   "the reference has no pin-1 triangle or circle near its "
                                   "pin-1 corner on " + assembly))
            else:
                frame = corner_frame(box, p1xy, marks.get("tie", (1, 1)))
                for reg in marks["regions"]:
                    pts = []
                    for u, v, *rest in reg["points"]:
                        x, y = frame.world(u, v)
                        sweep = (-rest[0] if frame.mirrored else rest[0]) if rest else None
                        pts.append([round(x, 6), round(y, 6)] + ([sweep] if sweep else []))
                    actions.append({"op": "add_region", "layer": assembly, "points": pts})
                for c in marks["circles"]:
                    x, y = frame.world(c["u"], c["v"])
                    actions.append({"op": "add_arc", "layer": assembly, "x": round(x, 6),
                                    "y": round(y, 6), "r": c["r"], "width": c["width"]})
                steps.append(_step("pin1-assembly", "planned",
                                   f"{len(marks['regions'])} triangle(s) and "
                                   f"{len(marks['circles'])} circle(s) copied from the reference, "
                                   "at the pin-1 corner"))

    # 3. Silk pin-1 dot: the reference's, beside pad 1, never on copper.
    if dot_rule is not None:
        res = status.get(dot_rule.id, {})
        sizes = [tuple(map(float, s)) for s in _params(dot_rule).get("sizes") or []]
        dots = [d for d in (marks or {}).get("silk_dots") or []
                if not sizes or any(abs(d["r"] - r) <= 0.005 and abs(d["width"] - w) <= 0.005
                                    for r, w in sizes)]
        centre = _pads_centre(pads)
        if res.get("status") == PASS:
            steps.append(_step("silk-dot", "ok", res.get("message", "")))
        elif marks is None or not dots:
            steps.append(_step("silk-dot", "manual",
                               "no silk pin-1 dot of an allowed size on the reference"))
        elif p1xy is None or centre is None:
            steps.append(_step("silk-dot", "manual", "the footprint has no pad 1 / A1"))
        else:
            d = dots[0]
            x, y = pad_frame(p1xy, centre).world(d["u"], d["v"])
            dot = Shape([((x, y), (x, y))], radius=d["r"] + d["width"] / 2, label="silk dot")
            clearance = 0.0
            silk_rule = _rule(rules, "footprint.silk-not-on-pads")
            if silk_rule is not None:
                clearance = float(_params(silk_rule).get("clearance_mm") or 0.0)
            near = min((gap(dot, s) for s in (_pad_shape(p) for p in pads) if s),
                       default=math.inf)
            if near < clearance - 1e-6:
                steps.append(_step("silk-dot", "manual",
                                   f"the reference's dot would sit {near:.3f} mm from a pad "
                                   f"(needs {clearance} mm): place it by hand"))
            else:
                actions.append({"op": "add_arc", "layer": str(d.get("layer") or "TopOverlay"),
                                "x": round(x, 6), "y": round(y, 6), "r": d["r"],
                                "width": d["width"]})
                steps.append(_step("silk-dot", "planned",
                                   f"dot r {d['r']} width {d['width']} beside pad 1, "
                                   f"{near:.3f} mm from copper"))

    for r in before["results"]:
        if r["rule"] not in {x.id for x in (des_rule, p1_rule, dot_rule) if x} \
                and r["status"] == FAIL:
            steps.append(_step(r["rule"], "manual", "not a finishing step: " + r["message"]))
    return {"footprint": footprint, "actions": actions, "steps": steps,
            "before": {"verdict": before["verdict"], "summary": before.get("summary")}}


# --- symbols ----------------------------------------------------------------------


def _norm(text: Any) -> str:
    return str(text or "").strip().upper()


def plan_symbol(target: dict, rules: list[Rule], pin_table: Optional[list[dict]] = None,
                symbol: str = "") -> dict[str, Any]:
    """Pin writes for a symbol: datasheet descriptions (and alternate
    functions) from ``pin_table`` where a pin's is empty, the rule's pin
    colour. Returns ``{rows, steps, before}``; ``rows`` go to rows_write
    (schlib/pin) with a ``?designator`` guard each."""
    before = verify("symbol", target, rules)
    status = {r["rule"]: r for r in before["results"]}
    pins = target.get("pins") or []
    table = {_norm(e.get("number") or e.get("pin")): e for e in pin_table or []}
    rows: dict[str, dict] = {}
    steps: list[dict] = []

    def row(pin: dict) -> dict:
        pid = str(pin.get("id") or "")
        return rows.setdefault(pid, {"id": pid, "?designator": pin.get("designator")})

    if _rule(rules, "symbol.pin-description") is not None:
        if status.get("symbol.pin-description", {}).get("status") == PASS:
            steps.append(_step("pin-description", "ok", "every pin has a description"))
        elif not table:
            steps.append(_step("pin-description", "manual",
                               "no pin table: give one (part_get_pinout or lib_read_pin_table)"))
        else:
            filled, unmatched = 0, []
            for pin in pins:
                if str(pin.get("description") or "").strip() or not pin.get("id"):
                    continue
                entry = table.get(_norm(pin.get("designator")))
                text = str((entry or {}).get("description") or "").strip()
                if not text:
                    unmatched.append(pin.get("designator"))
                    continue
                row(pin)["description"] = text
                funcs = (entry or {}).get("functions")
                if funcs and not str(pin.get("functions") or "").strip():
                    row(pin)["functions"] = (",".join(funcs) if isinstance(funcs, list)
                                             else str(funcs))
                filled += 1
            steps.append(_step("pin-description", "planned" if filled else "manual",
                               f"{filled} description(s) from the pin table"
                               + (f"; no datasheet text for {unmatched[:20]}" if unmatched else "")))

    colour_rule = _rule(rules, "symbol.pin-color")
    if colour_rule is not None:
        want = _params(colour_rule).get("color")
        if status.get(colour_rule.id, {}).get("status") == PASS:
            steps.append(_step("pin-color", "ok", "pin colours right"))
        elif want is None:
            steps.append(_step("pin-color", "manual", "no color in the rule's params"))
        else:
            wrong = [p for p in pins if p.get("id") and str(p.get("color")) != str(want)]
            for pin in wrong:
                row(pin)["color"] = int(want)
            steps.append(_step("pin-color", "planned", f"{len(wrong)} pin(s) to colour {want}"))

    for rid in ("symbol.pin-length", "symbol.pins-on-grid", "symbol.pins-match-table"):
        res = status.get(rid)
        if res and res["status"] == FAIL:
            steps.append(_step(rid, "manual", "not a finishing step (moves pins): "
                               + res["message"]))
    return {"symbol": symbol, "rows": [r for r in rows.values() if len(r) > 2],
            "steps": steps,
            "before": {"verdict": before["verdict"], "summary": before.get("summary")}}
