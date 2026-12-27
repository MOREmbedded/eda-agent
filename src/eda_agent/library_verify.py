# SPDX-License-Identifier: Apache-2.0
"""One gate for a library item before anyone else looks at it.

Every house rule that a machine can check is checked here, by its rule id,
with its values taken from the rule's ``params`` (skills ``rules.yaml``,
schema eda-agent/skill-rules/v1). A workspace's own rule with the same id
replaces the generic one, so the gate enforces that workspace's values.
Rules with no check here come back as ``manual``: they still need a look.

This module is the offline engine: it takes what the read tools already
return (``lib_get_footprint_primitives``, ``lib_get_pad_geometry``,
``rows_read`` of pcblib texts and schlib pins) and returns findings. It
never writes.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

PASS = "pass"
FAIL = "fail"
UNKNOWN = "unknown"   # the data needed to decide was not in the snapshot
MANUAL = "manual"     # no automatic check for this rule

#: Values a check uses when the rule carries no params of its own. House
#: values (layers, sizes, grids, colours) have no default: without them in
#: the rule's params the check answers manual instead of guessing.
DEFAULTS: dict[str, dict[str, Any]] = {
    "footprint.designator-string": {"text_kind": "string", "x_mm": 0.0, "y_mm": 0.0,
                                    "tol_mm": 0.01, "layer": "", "only_one": True,
                                    "justification": "center"},
    "footprint.silk-not-on-pads": {"clearance_mm": 0.0},
    "footprint.mm-on-grid": {"grid_mm": None, "tol_mm": 0.0005},
    "footprint.pin1-assembly-marker": {"layer": "", "triangle_leg_mm": None,
                                       "circle_r_mm": None, "tol_mm": 0.02},
    "footprint.silk-pin1-dot": {"sizes": [], "tol_mm": 0.005},
    "model3d.linked": {},
    "symbol.pin-description": {},
    "symbol.pin-color": {"color": None},
    "symbol.pin-length": {"length_mil": None},
    "symbol.pins-on-grid": {"grid_mil": 100},
    "symbol.pins-match-table": {},
    "symbol.no-overlaps": {"min_pitch_mil": 100, "tol_mil": 0.5},
    "symbol.used-pins-unchanged": {"tol_mil": 0.5},
    "footprint.no-overlaps": {"tol_mm": 0.0005},
    "footprint.used-pads-unchanged": {"tol_mm": 0.0005},
}

#: Rules the rules gate takes only from an automatic check: a verdict typed
#: by the agent ("pass") does not count for them. The .Designator was
#: handed over left-bottom justified, with the rule "answered", three
#: times.
AUTOMATIC_ONLY = frozenset({"footprint.designator-string", "symbol.no-overlaps",
                            "symbol.used-pins-unchanged", "footprint.no-overlaps",
                            "footprint.used-pads-unchanged"})

#: The checks only lib_presave_check has the data for (the server copy and
#: the where-used answer); the gate names it when they are missing.
PRESAVE_ONLY = frozenset({"symbol.used-pins-unchanged", "footprint.used-pads-unchanged"})

#: Text justification names -> Altium's MultilineTextAutoPosition number
#: (the ``justification`` field of the pcblib text rows).
JUSTIFICATION_CODES = {
    "top_left": 1, "center_left": 2, "bottom_left": 3,
    "top_center": 4, "center": 5, "bottom_center": 6,
    "top_right": 7, "center_right": 8, "bottom_right": 9,
}
_JUSTIFICATION_NAMES = {v: k for k, v in JUSTIFICATION_CODES.items()}
_JUSTIFICATION_NAMES[0] = "none (anchor = lower-left of the baseline)"


def justification_code(name: Any) -> Optional[int]:
    """The Altium number for a justification name ("center", "Center",
    "center/center", "middle" ...); None when it is not one."""
    if isinstance(name, int):
        return name if name in _JUSTIFICATION_NAMES else None
    key = re.sub(r"[\s\-/]+", "_", str(name or "").strip().lower())
    key = key.replace("centre", "center").replace("middle", "center")
    if key in ("center_center", "center"):
        return 5
    return JUSTIFICATION_CODES.get(key)


def justification_name(code: Any) -> str:
    try:
        return _JUSTIFICATION_NAMES.get(int(code), f"unknown ({code})")
    except (TypeError, ValueError):
        return f"unknown ({code})"


def _mech_number(name: Any) -> Optional[int]:
    """19 for "Mechanical 19", "M19", "Mechanical Layer 19"; else None."""
    m = re.fullmatch(r"(?:m|mech|mechanical|mechanicallayer)(\d+)", _layer_key(name))
    return int(m.group(1)) if m else None


def same_layer(a: Any, b: Any) -> bool:
    """Two layer names for the same layer, loosely: case, spaces and
    "Mechanical 19" / "M19" / "Mechanical Layer 19" spellings folded. Two
    numbered layers are the same only by number."""
    na, nb = _mech_number(a), _mech_number(b)
    if na is not None and nb is not None:
        return na == nb
    ka, kb = _layer_key(a), _layer_key(b)
    return bool(ka) and bool(kb) and (ka == kb or ka in kb or kb in ka)


#: How far a centred String ".Designator" in Altium's default stroke font
#: starts left of and below its centre, per mm of text height: the corner
#: Altium's API gives as XLocation / YLocation. Read live on AD 26.12 and
#: in 33 library files.
_DESIGNATOR_CORNER = (4.998387, 0.333225)

#: A .Designator drawn further than this from its Location (mm) is wrong.
_DRAWN_TOL_MM = 0.1

#: An anchor beyond this (mm) is Altium's "never set" value, not a place.
_ANCHOR_LIMIT_MM = 5000.0


def _point(row: dict, x: str, y: str) -> Optional[tuple[float, float]]:
    px, py = _f(row.get(x)), _f(row.get(y))
    if px is None or py is None or max(abs(px), abs(py)) > _ANCHOR_LIMIT_MM:
        return None
    return px, py


def justification_used(row: dict) -> Optional[bool]:
    """Whether Altium draws this text by its justification. A String keeps
    a justification number that Altium ignores until the text is anchored
    (``justified``, AdvanceSnapping in its API): it is left-bottom then,
    and Properties shows it so. None when that was not read, or when the
    flag says no while the text has an anchor of its own."""
    if _bool(row.get("multiline")) or _f(row.get("justification")) in (0, 3):
        return True
    flag = _bool(row.get("justified"))
    if flag is not False:
        return flag
    corner, anchor = _point(row, "x", "y"), _point(row, "anchor_x", "anchor_y")
    if corner and anchor and math.dist(corner, anchor) > 0.001:
        return None
    return False


def designator_location(row: dict) -> tuple[Optional[tuple[float, float]], str]:
    """The Location (mm) the Properties panel shows for a text and "" ; or
    (None, why it is not known). It is the text's anchor when Altium uses
    its justification, else the lower-left corner the API gives as x, y."""
    corner = _point(row, "x", "y")
    if corner is None:
        return None, "position not read"
    # A Frame's Location is its corner; a String's is with none or bottom left.
    if _bool(row.get("multiline")) or _f(row.get("justification")) in (0, 3):
        return corner, ""
    used = justification_used(row)
    if used is None:
        return None, ("whether Altium uses its justification was not read (deploy the current "
                      "script and reload it in Altium)")
    if not used:
        return corner, ""
    anchor = _point(row, "anchor_x", "anchor_y")
    return (anchor, "") if anchor else (None, "its anchor was not read")


def designator_centre(row: dict) -> Optional[tuple[float, float]]:
    """Where a centred ``.Designator`` is really drawn, worked out from its
    corner; None for a font whose size is not known here."""
    corner, height = _point(row, "x", "y"), _f(row.get("height"))
    if (corner is None or not height or _f(row.get("justification")) != 5
            or _bool(row.get("multiline")) or _bool(row.get("mirrored"))
            or _f(row.get("text_kind")) or (_f(row.get("font_id")) or 1) != 1):
        return None
    angle = math.radians(_f(row.get("rotation")) or 0.0)
    dx, dy = _DESIGNATOR_CORNER[0] * height, _DESIGNATOR_CORNER[1] * height
    return (corner[0] + dx * math.cos(angle) - dy * math.sin(angle),
            corner[1] + dx * math.sin(angle) + dy * math.cos(angle))


def designator_faults(row: dict) -> tuple[list[str], list[str]]:
    """What is wrong with how Altium holds a centred ``.Designator``, and
    what was not read: its justification not in use, or the text drawn away
    from its Location."""
    if _f(row.get("justification")) != 5 or _bool(row.get("multiline")):
        return [], []
    used = justification_used(row)
    if used is None:
        return [], ["whether Altium uses the justification not read (deploy the current script "
                    "and reload it in Altium)"]
    if not used:
        return [".Designator holds center, but Altium does not use it: Properties shows it "
                "bottom_left (set Justification there again, both buttons)"], []
    where, drawn = designator_location(row)[0], designator_centre(row)
    if where and drawn and math.dist(where, drawn) > _DRAWN_TOL_MM:
        return [f".Designator is drawn centred on ({drawn[0]:.3f}, {drawn[1]:.3f}) mm, away "
                f"from its Location ({where[0]:.3f}, {where[1]:.3f})"], []
    return [], []


#: Layer-name hints, case folded with spaces removed.
_SILK = ("overlay", "silk")


@dataclass
class Rule:
    """A rule as the gate needs it; :func:`as_rules` makes these from the
    skills catalog's Rule objects or from plain dicts."""
    id: str
    severity: str = "must"
    rule: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    applies_to: tuple[str, ...] = ()


def as_rules(items: Iterable[Any]) -> list[Rule]:
    out = []
    for item in items or []:
        get = (item.get if isinstance(item, dict)
               else lambda k, d=None, _i=item: getattr(_i, k, d))
        applies = get("applies_to", ()) or ()
        if isinstance(applies, str):
            applies = tuple(a.strip() for a in applies.split(",") if a.strip())
        out.append(Rule(id=str(get("id", "")), severity=str(get("severity", "must") or "must"),
                        rule=str(get("rule", "") or ""), params=dict(get("params", {}) or {}),
                        applies_to=tuple(applies)))
    return [r for r in out if r.id]


def _params(rule: Rule) -> dict[str, Any]:
    merged = dict(DEFAULTS.get(rule.id, {}))
    merged.update({k: v for k, v in rule.params.items() if v is not None})
    return merged


def _result(rule: Rule, status: str, message: str, **details: Any) -> dict:
    return {"rule": rule.id, "severity": rule.severity, "status": status,
            "message": message, **({"details": details} if details else {})}


def _layer_key(name: Any) -> str:
    return re.sub(r"[\s_\-]+", "", str(name or "")).lower()


def _on_layer(obj: dict, layer: str, mech: Any = None) -> bool:
    """Whether an object is on ``layer``, by the layer's own name
    ("Mechanical19"), by the name the library gives it (``layer_name``,
    "Top Designator"), or by the rule's mechanical number ``mech``."""
    number = _mech_number(obj.get("layer"))
    if number is not None and mech is not None and number == _f(mech):
        return True
    want, wanted_number = _layer_key(layer), _mech_number(layer)
    if not want:
        return False
    if number is not None and number == wanted_number:
        return True
    for name in (obj.get("layer"), obj.get("layer_name")):
        have = _layer_key(name)
        if have == want or (wanted_number is None and want in have):
            return True
    return False


def _layer_unnamed(obj: dict, layer: str) -> bool:
    """A numbered layer whose name in the library was not read, asked for
    by name: neither on the layer nor off it."""
    return (_mech_number(obj.get("layer")) is not None and not obj.get("layer_name")
            and _mech_number(layer) is None)


def _layer_label(obj: dict) -> str:
    layer, name = str(obj.get("layer")), str(obj.get("layer_name") or "")
    return layer if not name or same_layer(layer, name) else f"{layer} ({name})"


def name_layers(snap: dict, mech_layers: Iterable[dict]) -> dict:
    """Give every object of a snapshot on a mechanical layer the name the
    library has for that layer (``layer_name``). Rules name layers so."""
    names = {n: str(m.get("name") or "") for m in mech_layers or []
             if (n := _mech_number(m.get("layer"))) is not None}
    prims = snap.get("primitives") or {}
    lists = [prims.get(k) for k in ("texts", "tracks", "arcs", "regions", "fills")]
    for objects in [*lists, snap.get("text_rows")]:
        for obj in objects or []:
            if not obj.get("layer_name") and names.get(_mech_number(obj.get("layer"))):
                obj["layer_name"] = names[_mech_number(obj.get("layer"))]
    return snap


def _is_silk(obj: dict) -> bool:
    have = _layer_key(obj.get("layer"))
    return any(h in have for h in _SILK)


def _f(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


# --- geometry (mm) ------------------------------------------------------------

Point = tuple[float, float]


def _seg_seg(a: Point, b: Point, c: Point, d: Point) -> float:
    """Shortest distance between segments ab and cd (0 when they cross)."""
    def cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    d1, d2 = cross(c, d, a), cross(c, d, b)
    d3, d4 = cross(a, b, c), cross(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return 0.0
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def _pt_seg(p: Point, a: Point, b: Point) -> float:
    ax, ay = b[0] - a[0], b[1] - a[1]
    length = ax * ax + ay * ay
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay)
                                         / length))
    return math.hypot(p[0] - (a[0] + t * ax), p[1] - (a[1] + t * ay))


def _inside(p: Point, poly: list[Point]) -> bool:
    inside = False
    j = len(poly) - 1
    for i, (xi, yi) in enumerate(poly):
        xj, yj = poly[j]
        if (yi > p[1]) != (yj > p[1]) and \
                p[0] < (xj - xi) * (p[1] - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


@dataclass
class Shape:
    """A pad or silk object as a centre line (segments) grown by ``radius``,
    or a filled polygon (``radius`` 0)."""
    segments: list[tuple[Point, Point]]
    radius: float = 0.0
    polygon: Optional[list[Point]] = None
    label: str = ""


def _pad_shape(pad: dict) -> Optional[Shape]:
    x, y = _f(pad.get("copper_x_mm", pad.get("x_mm"))), _f(pad.get("copper_y_mm", pad.get("y_mm")))
    w, h = _f(pad.get("w_mm")), _f(pad.get("h_mm"))
    if None in (x, y, w, h):
        return None
    angle = math.radians(_f(pad.get("rotation")) or 0.0)
    cos, sin = math.cos(angle), math.sin(angle)

    def at(dx: float, dy: float) -> Point:
        return (x + dx * cos - dy * sin, y + dx * sin + dy * cos)
    shape = str(pad.get("shape") or "").lower()
    label = f"pad {pad.get('name', '')}"
    if "round" in shape and "rect" not in shape or "circle" in shape or "oval" in shape:
        r = min(w, h) / 2
        half = (max(w, h) - min(w, h)) / 2
        a, b = ((at(-half, 0), at(half, 0)) if w >= h else (at(0, -half), at(0, half)))
        return Shape([(a, b)], radius=r, label=label)
    corners = [at(-w / 2, -h / 2), at(w / 2, -h / 2), at(w / 2, h / 2), at(-w / 2, h / 2)]
    return Shape([(corners[i], corners[(i + 1) % 4]) for i in range(4)], polygon=corners,
                 label=label)


def _silk_shapes(prims: dict) -> list[Shape]:
    shapes = []
    for t in prims.get("tracks") or []:
        if _is_silk(t):
            shapes.append(Shape([((t["x1"], t["y1"]), (t["x2"], t["y2"]))],
                                radius=(_f(t.get("width")) or 0) / 2, label="silk track"))
    for a in prims.get("arcs") or []:
        if not _is_silk(a):
            continue
        xc, yc, r = _f(a.get("xc")), _f(a.get("yc")), _f(a.get("r"))
        start, end = _f(a.get("start")) or 0.0, _f(a.get("end"))
        end = 360.0 if end is None else end
        if None in (xc, yc, r):
            continue
        sweep = (end - start) % 360 or 360.0
        steps = max(4, int(sweep / 10))
        pts = [(xc + r * math.cos(math.radians(start + sweep * k / steps)),
                yc + r * math.sin(math.radians(start + sweep * k / steps)))
               for k in range(steps + 1)]
        shapes.append(Shape(list(zip(pts, pts[1:])), radius=(_f(a.get("width")) or 0) / 2,
                            label="silk arc"))
    for kind in ("regions", "fills"):
        for b in prims.get(kind) or []:
            if _is_silk(b):
                box = [(b["x1"], b["y1"]), (b["x2"], b["y1"]), (b["x2"], b["y2"]), (b["x1"], b["y2"])]
                shapes.append(Shape([(box[i], box[(i + 1) % 4]) for i in range(4)],
                                    polygon=box, label="silk " + kind[:-1]))
    return shapes


def gap(a: Shape, b: Shape) -> float:
    """Clearance between two shapes, negative when they overlap."""
    centre = min(_seg_seg(p, q, r, s) for p, q in a.segments for r, s in b.segments)
    for poly, other in ((a.polygon, b), (b.polygon, a)):
        if poly and other.segments and _inside(other.segments[0][0], poly):
            centre = 0.0
    return centre - a.radius - b.radius


# --- footprint checks -----------------------------------------------------------

def _designators(texts: list[dict]) -> list[dict]:
    return [t for t in texts if str(t.get("text", "")).strip().lower() == ".designator"]


def check_designator(rule: Rule, snap: dict) -> dict:
    p = _params(rule)
    texts = (snap.get("primitives") or {}).get("texts") or []
    rows = _designators(snap.get("text_rows") or [])
    found = _designators(texts)
    if not found:
        return _result(rule, FAIL, "no .Designator text")
    problems, unknown = [], []
    layer, mech = str(p.get("layer") or ""), p.get("mech")
    on_layer = [t for t in found if _on_layer(t, layer, mech)] if layer else found
    if layer and not on_layer:
        labels = ", ".join(sorted({_layer_label(t) for t in found}))
        if any(_layer_unnamed(t, layer) for t in found):
            unknown.append(f"on {labels}, whose name in this library was not read, so not "
                           f"known to be {layer}")
        else:
            problems.append(f".Designator is not on {layer} (found on {labels})")
    if p.get("only_one") and len(found) > 1:
        problems.append(f"{len(found)} .Designator texts (on "
                        + ", ".join(_layer_label(t) for t in found) + "); exactly one allowed")
    target = (on_layer or found)[0]
    row = next((r for r in rows if not layer or _on_layer(r, layer, mech)),
               rows[0] if len(rows) == 1 else None)
    box = [_f(target.get(k)) for k in ("x1", "y1", "x2", "y2")]
    tol = float(p["tol_mm"])
    if None not in box:
        where, why_not = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), ""
        label = "text centre at"
    else:
        # No box (AD 26.12 gives none): the Location the Properties panel
        # shows, which the house rule wants to read exactly x_mm / y_mm.
        where, why_not = designator_location(
            {**target, **{k: v for k, v in (row or {}).items() if v is not None}})
        label = "Location"
    if where is None:
        unknown.append("Location not known: " + why_not)
    elif abs(where[0] - float(p["x_mm"])) > tol or abs(where[1] - float(p["y_mm"])) > tol:
        problems.append(f"{label} ({where[0]:.3f}, {where[1]:.3f}) mm, wanted "
                        f"({p['x_mm']}, {p['y_mm']}) +- {tol}")
    multiline = None
    just_read: Optional[int] = None
    if row is not None:
        multiline = _bool(row.get("multiline"))
        try:
            just_read = int(row.get("justification"))
        except (TypeError, ValueError):
            just_read = None
    kind = str(p.get("text_kind") or "").lower()
    if kind:
        if multiline is None:
            unknown.append("text type (String/Frame) not read")
        else:
            actual = "frame" if multiline else "string"
            if actual != kind:
                problems.append(f".Designator is a {actual.upper()}, must be a {kind.upper()}")
    want_just = p.get("justification")
    if want_just:
        code = justification_code(want_just)
        if code is None:
            unknown.append(f"rule justification {want_just!r} is not a justification name")
        elif just_read is None:
            unknown.append("justification not read (deploy the current script and "
                           "reload it in Altium)")
        elif just_read != code:
            problems.append(f".Designator justification is {justification_name(just_read)}, "
                            f"must be {justification_name(code)} (Properties > "
                            "Justification, both buttons)")
        elif code == 5:
            wrong, not_read = designator_faults({**target, **(row or {})})
            problems += wrong
            if where is not None:       # else said with the Location above
                unknown += not_read
    if problems:
        return _result(rule, FAIL, "; ".join(problems))
    if unknown:
        return _result(rule, UNKNOWN, "; ".join(unknown) + "; the rest is right")
    return _result(rule, PASS, ".Designator: one, right layer, Location on target, "
                   + (kind or "any") + " text"
                   + (f", {justification_name(justification_code(want_just))} justified"
                      if want_just else ""))


def check_silk_on_pads(rule: Rule, snap: dict) -> dict:
    p = _params(rule)
    pads = [s for s in (_pad_shape(pad) for pad in snap.get("pads") or []) if s]
    silk = _silk_shapes(snap.get("primitives") or {})
    if not pads:
        return _result(rule, UNKNOWN, "no pad geometry")
    clearance = float(p["clearance_mm"])
    hits = []
    for s in silk:
        for pad in pads:
            g = gap(s, pad)
            if g < clearance - 1e-6:
                hits.append({"silk": s.label, "pad": pad.label, "gap_mm": round(g, 4)})
    if hits:
        return _result(rule, FAIL, f"{len(hits)} silk objects closer than {clearance} mm to a pad",
                       hits=hits[:20])
    return _result(rule, PASS, f"{len(silk)} silk objects clear of {len(pads)} pads")


def _on_grid(value: Optional[float], grid: float, tol: float) -> bool:
    if value is None:
        return True
    k = round(value / grid)
    return abs(value - k * grid) <= tol


def check_grid(rule: Rule, snap: dict) -> dict:
    p = _params(rule)
    if p.get("grid_mm") is None:
        return _result(rule, MANUAL, "no grid_mm in the rule's params")
    grid, tol = float(p["grid_mm"]), float(p["tol_mm"])
    off = [pad.get("name") for pad in snap.get("pads") or []
           if not (_on_grid(_f(pad.get("x_mm")), grid, tol)
                   and _on_grid(_f(pad.get("y_mm")), grid, tol))]
    if not snap.get("pads"):
        return _result(rule, UNKNOWN, "no pad geometry")
    if off:
        return _result(rule, FAIL, f"{len(off)} pad centres off the {grid} mm grid",
                       pads=off[:30])
    return _result(rule, PASS, f"all pad centres on the {grid} mm grid")


def check_pin1_assembly(rule: Rule, snap: dict) -> dict:
    p = _params(rule)
    layer = str(p.get("layer") or "")
    if not layer or p.get("triangle_leg_mm") is None or p.get("circle_r_mm") is None:
        return _result(rule, MANUAL, "layer, triangle_leg_mm and circle_r_mm are not all "
                       "in the rule's params")
    prims = snap.get("primitives") or {}
    tol = float(p["tol_mm"])
    leg, radius = float(p["triangle_leg_mm"]), float(p["circle_r_mm"])
    want_area = leg * leg / 2
    mech = p.get("mech")
    regions = [r for r in prims.get("regions") or [] if _on_layer(r, layer, mech)]
    triangles = [r for r in regions
                 if _f(r.get("area")) is not None and abs(float(r["area"]) - want_area)
                 <= max(tol * leg * 2, 0.02 * want_area)]
    circles = [a for a in prims.get("arcs") or []
               if _on_layer(a, layer, mech) and _f(a.get("r")) is not None
               and abs(float(a["r"]) - radius) <= tol
               and ((_f(a.get("end")) or 360.0) - (_f(a.get("start")) or 0.0)) % 360 == 0]
    problems = []
    if not triangles:
        problems.append(f"no filled triangle (legs {leg} mm, area {want_area:.4f} mm2) on {layer}"
                        + (f"; regions there: {[r.get('area') for r in regions]}" if regions else ""))
    if not circles:
        problems.append(f"no circle r {radius} mm on {layer}")
    if problems and any(_layer_unnamed(o, layer) for k in ("regions", "arcs")
                        for o in prims.get(k) or []):
        return _result(rule, UNKNOWN, "the library's layer names were not read, so not known "
                       f"which layer is {layer}")
    if problems:
        return _result(rule, FAIL, "; ".join(problems))
    return _result(rule, PASS, f"pin-1 triangle and circle r {radius} mm on {layer}")


def check_silk_dot(rule: Rule, snap: dict) -> dict:
    p = _params(rule)
    tol = float(p["tol_mm"])
    sizes = [tuple(map(float, s)) for s in p.get("sizes") or []]
    if not sizes:
        return _result(rule, MANUAL, "no sizes [[r_mm, width_mm], ...] in the rule's params")
    arcs = [a for a in (snap.get("primitives") or {}).get("arcs") or [] if _is_silk(a)]
    dots = [a for a in arcs if any(abs((_f(a.get("r")) or -1) - r) <= tol
                                   and abs((_f(a.get("width")) or -1) - w) <= tol
                                   for r, w in sizes)]
    if not dots:
        return _result(rule, FAIL, "no silk pin-1 dot of an allowed size (r, width): "
                       + ", ".join(f"({r}, {w})" for r, w in sizes),
                       silk_arcs=[{"r": a.get("r"), "width": a.get("width")} for a in arcs][:10])
    return _result(rule, PASS, f"silk pin-1 dot r {dots[0].get('r')} width {dots[0].get('width')}")


def check_model3d(rule: Rule, snap: dict) -> dict:
    models = (snap.get("primitives") or {}).get("body_models")
    if models is None:
        return _result(rule, UNKNOWN, "3D bodies not read")
    linked = [m for m in models if m.get("has_model")]
    if not linked:
        return _result(rule, FAIL, "no 3D model linked")
    return _result(rule, PASS, f"{len(linked)} 3D model(s) linked",
                   models=[m.get("identifier") or m.get("model_file") for m in linked])


# --- symbol checks -----------------------------------------------------------------

def check_pin_description(rule: Rule, snap: dict) -> dict:
    pins = snap.get("pins") or []
    if not pins:
        return _result(rule, UNKNOWN, "no pins read")
    empty = [p.get("designator") for p in pins if not str(p.get("description") or "").strip()]
    if empty:
        return _result(rule, FAIL, f"{len(empty)} of {len(pins)} pins have no description",
                       pins=empty[:40])
    return _result(rule, PASS, f"all {len(pins)} pins have a description")


def check_pin_color(rule: Rule, snap: dict) -> dict:
    p = _params(rule)
    pins = snap.get("pins") or []
    if not pins:
        return _result(rule, UNKNOWN, "no pins read")
    colours: dict[str, list] = {}
    for pin in pins:
        colours.setdefault(str(pin.get("color")), []).append(pin.get("designator"))
    want = p.get("color")
    if want is not None:
        wrong = [d for c, ds in colours.items() if c != str(want) for d in ds]
        if wrong:
            return _result(rule, FAIL, f"{len(wrong)} pins not colour {want}", pins=wrong[:40])
        return _result(rule, PASS, f"all pins colour {want}")
    if len(colours) > 1:
        return _result(rule, FAIL, "pins have different colours",
                       colours={c: ds[:10] for c, ds in colours.items()})
    return _result(rule, PASS, "all pins the same colour")


def check_pin_length(rule: Rule, snap: dict) -> dict:
    want = _params(rule).get("length_mil")
    pins = snap.get("pins") or []
    if want is None:
        return _result(rule, MANUAL, "no length_mil in the rule's params")
    if not pins:
        return _result(rule, UNKNOWN, "no pins read")
    wrong = [p.get("designator") for p in pins
             if _f(p.get("length")) is None or abs(float(p["length"]) - float(want)) > 0.5]
    if wrong:
        return _result(rule, FAIL, f"{len(wrong)} pins not {want} mil long", pins=wrong[:40])
    return _result(rule, PASS, f"all pins {want} mil")


def check_pins_on_grid(rule: Rule, snap: dict) -> dict:
    grid = float(_params(rule)["grid_mil"])
    pins = snap.get("pins") or []
    if not pins:
        return _result(rule, UNKNOWN, "no pins read")
    off = [p.get("designator") for p in pins
           if not (_on_grid(_f(p.get("x")), grid, 0.5) and _on_grid(_f(p.get("y")), grid, 0.5))]
    if off:
        return _result(rule, FAIL, f"{len(off)} pins off the {grid:g} mil grid", pins=off[:40])
    return _result(rule, PASS, f"all pins on the {grid:g} mil grid")


def _norm_name(name: Any) -> str:
    return re.sub(r"[\s_/\\-]+", "", str(name or "")).upper()


def check_pins_match_table(rule: Rule, snap: dict) -> dict:
    table = snap.get("pin_table")
    pins = snap.get("pins") or []
    if not table:
        return _result(rule, UNKNOWN, "no pin table given (pinout file or datasheet)")
    have = {str(p.get("designator")).strip().upper(): p.get("name") for p in pins}
    want = {str(t.get("number") or t.get("designator")).strip().upper(): t.get("name")
            for t in table}
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    renamed = [{"pin": k, "symbol": have[k], "table": want[k]} for k in sorted(set(want) & set(have))
               if want[k] and _norm_name(want[k]) != _norm_name(have[k])]
    if missing or extra or renamed:
        return _result(rule, FAIL, f"{len(missing)} missing, {len(extra)} extra, "
                       f"{len(renamed)} names differ",
                       missing=missing[:40], extra=extra[:40], renamed=renamed[:40])
    return _result(rule, PASS, f"all {len(want)} pins match the table by number and name")


# --- overlaps and the server copy (lib_presave_check) ----------------------------

#: Pin orientation 0-3 as a unit step from the body end to the electrical end.
_PIN_DIR = {0: (1, 0), 1: (0, 1), 2: (-1, 0), 3: (0, -1)}


def pin_orientation(value: Any) -> Optional[int]:
    """A pin orientation as Altium's 0-3 (0 right, 1 up, 2 left, 3 down),
    from either form it comes in: the bridge's pin rows give degrees
    (0/90/180/270), a .SchLib file and the enum give 0-3."""
    number = _f(value)
    if number is None:
        return None
    if number in (0, 1, 2, 3):
        return int(number)
    return int(round(number / 90.0)) % 4


def pin_segment(pin: dict) -> Optional[tuple[Point, Point]]:
    """(body end, electrical end) of a pin in mil; Altium's Location is the
    body end. None when a field is missing."""
    x, y, length = _f(pin.get("x")), _f(pin.get("y")), _f(pin.get("length"))
    try:
        dx, dy = _PIN_DIR[pin_orientation(pin.get("orientation"))]
    except (KeyError, TypeError, ValueError):
        return None
    if None in (x, y, length):
        return None
    return (x, y), (x + dx * length, y + dy * length)


def _part(obj: dict) -> int:
    try:
        return int(_f(obj.get("part")) or 0)
    except (TypeError, ValueError):
        return 0


def _mode(obj: dict) -> int:
    try:
        return int(_f(obj.get("mode")) or 0)
    except (TypeError, ValueError):
        return 0


def _in_part(objects: list[dict], part: int, mode: int) -> list[dict]:
    """The objects drawn in one part and display mode: its own and part
    zero's (Altium shows part zero in every part)."""
    return [o for o in objects if _part(o) in (part, 0) and _mode(o) == mode]


def _pin_label(pin: dict) -> str:
    name = str(pin.get("name") or "").strip()
    return f"{pin.get('designator')}" + (f" {name}" if name else "")


def check_symbol_overlaps(rule: Rule, snap: dict) -> dict:
    """No two pins of one part (part zero counts in every part) end at the
    same point, touch or cross, or sit closer than ``min_pitch_mil`` side
    by side (their names would overlap); no pin's electrical end is inside
    a rectangle; no text sits on a pin."""
    p = _params(rule)
    tol, pitch = float(p["tol_mil"]), float(p["min_pitch_mil"] or 0)
    pins = snap.get("pins") or []
    if not pins:
        return _result(rule, UNKNOWN, "no pins read")
    rects = snap.get("rectangles")
    texts = snap.get("texts")
    groups = sorted({(_part(o), _mode(o)) for o in pins if _part(o)} or {(0, 0)})
    hits: list[dict] = []
    seen: set = set()

    def hit(what: str, part: int, **more: Any) -> None:
        key = (what, tuple(sorted(str(v) for v in more.values())))
        if key not in seen:
            seen.add(key)
            hits.append({"what": what, "part": part, **more})

    for part, mode in groups:
        here = _in_part(pins, part, mode)
        segs = [(pin, pin_segment(pin)) for pin in here]
        segs = [(pin, s) for pin, s in segs if s]
        for i, (a, sa) in enumerate(segs):
            for b, sb in segs[i + 1:]:
                ends = math.hypot(sa[1][0] - sb[1][0], sa[1][1] - sb[1][1])
                if ends <= tol:
                    hit("pins end at the same point", part, pins=[_pin_label(a), _pin_label(b)],
                        at=list(sa[1]))
                elif _seg_seg(sa[0], sa[1], sb[0], sb[1]) <= tol:
                    hit("pins touch or cross", part, pins=[_pin_label(a), _pin_label(b)])
                elif pitch and pin_orientation(a.get("orientation")) == \
                        pin_orientation(b.get("orientation")):
                    horizontal = pin_orientation(a.get("orientation")) % 2 == 0
                    same_side = abs((sa[0][0] - sb[0][0]) if horizontal
                                    else (sa[0][1] - sb[0][1])) <= tol
                    apart = abs((sa[0][1] - sb[0][1]) if horizontal else (sa[0][0] - sb[0][0]))
                    if same_side and apart < pitch - tol:
                        hit(f"pins closer than {pitch:g} mil side by side", part,
                            pins=[_pin_label(a), _pin_label(b)], apart_mil=round(apart, 2))
        for r in _in_part(rects or [], part, mode):
            x1, y1, x2, y2 = (_f(r.get(k)) for k in ("x1", "y1", "x2", "y2"))
            if None in (x1, y1, x2, y2):
                continue
            lo_x, hi_x, lo_y, hi_y = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
            for pin, (_body, end) in segs:
                if lo_x + tol < end[0] < hi_x - tol and lo_y + tol < end[1] < hi_y - tol:
                    hit("pin end inside a rectangle", part, pins=[_pin_label(pin)],
                        rectangle=[x1, y1, x2, y2])
        for t in _in_part(texts or [], part, mode):
            tx, ty = _f(t.get("x")), _f(t.get("y"))
            if tx is None or ty is None:
                continue
            for pin, (body, end) in segs:
                if _pt_seg((tx, ty), body, end) <= max(tol, 10.0):
                    hit("text on a pin", part, pins=[_pin_label(pin)],
                        text=str(t.get("text") or "")[:40], at=[tx, ty])
    not_read = [k for k, v in (("rectangles", rects), ("texts", texts)) if v is None]
    if hits:
        return _result(rule, FAIL, f"{len(hits)} overlaps in {len(groups)} part(s)",
                       hits=hits[:40], not_read=not_read)
    message = f"no overlaps among {len(pins)} pins in {len(groups)} part(s)"
    if not_read:
        return _result(rule, UNKNOWN, message + "; not read: " + ", ".join(not_read))
    return _result(rule, PASS, message)


def _pad_layer_key(pad: dict) -> str:
    return _layer_key(pad.get("layer") or "multilayer")


def _layers_meet(a: dict, b: dict) -> bool:
    ka, kb = _pad_layer_key(a), _pad_layer_key(b)
    return ka == kb or "multi" in ka or "multi" in kb


def check_footprint_overlaps(rule: Rule, snap: dict) -> dict:
    """No copper of two different pads overlaps on a layer they share, and
    no pad is a copy of another one (same name, place and size). Pads of
    one name may overlap: that is how an odd pad is built."""
    tol = float(_params(rule)["tol_mm"])
    pads = snap.get("pads") or []
    if not pads:
        return _result(rule, UNKNOWN, "no pad geometry")
    shaped = [(pad, _pad_shape(pad)) for pad in pads]
    shaped = [(pad, s) for pad, s in shaped if s]
    hits = []
    for i, (a, sa) in enumerate(shaped):
        for b, sb in shaped[i + 1:]:
            if not _layers_meet(a, b):
                continue
            same_name = str(a.get("name")) == str(b.get("name"))
            if same_name:
                keys = ("x_mm", "y_mm", "w_mm", "h_mm", "rotation")
                if all(abs((_f(a.get(k)) or 0) - (_f(b.get(k)) or 0)) <= tol for k in keys):
                    hits.append({"what": "pad copied onto itself", "pads": [a.get("name")] * 2,
                                 "at": [a.get("x_mm"), a.get("y_mm")]})
                continue
            g = gap(sa, sb)
            if g <= tol:  # a polygon pair that overlaps or touches comes back as 0
                hits.append({"what": "pads overlap or touch",
                             "pads": [a.get("name"), b.get("name")],
                             "gap_mm": round(g, 4)})
    if hits:
        return _result(rule, FAIL, f"{len(hits)} pad overlaps", hits=hits[:40])
    return _result(rule, PASS, f"no overlaps among {len(pads)} pads")


_PIN_KEYS = ("part", "mode", "x", "y", "orientation", "length", "hidden")
_PAD_KEYS = ("x_mm", "y_mm", "w_mm", "h_mm", "rotation", "shape", "hole_mm", "layer")


def _norm(value: Any) -> Any:
    flag = _bool(value)
    if flag is not None:
        return flag
    number = _f(value)
    return number if number is not None else str(value or "").strip().lower()


def _field(item: dict, key: str) -> Any:
    """One compared field, in one form whichever reader gave it: Altium's
    pin rows leave mode and hidden blank where the .SchLib file says 0 and
    false (live 2026-12-27), and give orientation in degrees."""
    if key == "orientation":
        return float(pin_orientation(item.get(key)) or 0)
    if key == "mode":
        return float(_mode(item))
    if key == "hidden":
        value = item.get(key)
        flag = _bool(value)
        return flag if flag is not None else bool(_f(value) or 0)
    return _norm(item.get(key))


def _by_name(items: list[dict], name_key: str, keys: tuple[str, ...]) -> dict[str, list]:
    out: dict[str, list] = {}
    for item in items:
        out.setdefault(str(item.get(name_key) or "").strip().upper(), []).append(
            tuple(_field(item, k) for k in keys))
    for v in out.values():
        v.sort(key=lambda t: tuple(str(x) for x in t))
    return out


def _close(a: tuple, b: tuple, tol: float) -> bool:
    for x, y in zip(a, b):
        if isinstance(x, float) and isinstance(y, float):
            if abs(x - y) > tol:
                return False
        elif x != y:
            return False
    return True


def compare_to_server(current: list[dict], server: list[dict], name_key: str,
                      keys: tuple[str, ...], tol: float) -> dict:
    """What moved between the server copy and now, by pin or pad name:
    ``missing`` (on the server, gone now), ``added``, ``changed`` with the
    old and new values of ``keys``. Names and descriptions may change; the
    place, length, side, part and hidden state of a used pin may not."""
    now, before = _by_name(current, name_key, keys), _by_name(server, name_key, keys)
    changed = []
    for name in sorted(set(now) & set(before)):
        a, b = before[name], now[name]
        if len(a) != len(b) or not all(_close(x, y, tol) for x, y in zip(a, b)):
            changed.append({"name": name, "server": [dict(zip(keys, t)) for t in a],
                            "now": [dict(zip(keys, t)) for t in b]})
    return {"missing": sorted(set(before) - set(now)), "added": sorted(set(now) - set(before)),
            "changed": changed}


def _against_server(rule: Rule, snap: dict, what: str, items: list[dict], name_key: str,
                    keys: tuple[str, ...], tol: float) -> dict:
    server = snap.get("server")
    if not items:
        return _result(rule, UNKNOWN, f"no {what}s read")
    if not server or server.get(what + "s") is None:
        why = (server or {}).get("why") or "no server copy to compare with"
        return _result(rule, UNKNOWN, f"{why}: run lib_presave_check (it fetches the "
                       "server copy), or lib_presave_baseline right after opening the item")
    diff = compare_to_server(items, server[what + "s"], name_key, keys, tol)
    source = server.get("source", "server copy")
    if not (diff["missing"] or diff["added"] or diff["changed"]):
        return _result(rule, PASS, f"all {len(items)} {what}s where they are in {source}")
    if server.get("fractions") and not (diff["missing"] or diff["added"]):
        small = all(all(abs((_f(o.get(k)) or 0) - (_f(n.get(k)) or 0)) < 10
                        for o, n in zip(c["server"], c["now"]) for k in ("x", "y", "length"))
                    for c in diff["changed"])
        if small:
            return _result(rule, UNKNOWN, f"{len(diff['changed'])} {what}s differ by less than "
                           "10 mil from a server copy whose sub-10-mil remainders are not read",
                           **diff)
    usage = snap.get("usage") or {}
    moved = (f"{len(diff['changed'])} {what}s changed, {len(diff['missing'])} gone, "
             f"{len(diff['added'])} new against {source}")
    state = usage.get("state")
    if state == "unused":
        return _result(rule, PASS, moved + "; allowed: " + (usage.get("verdict") or
                                                             "used in no project"), **diff)
    if state == "used":
        return _result(rule, FAIL, moved + "; the item is used in "
                       + ", ".join(usage.get("projects") or ["a project"])
                       + ": a used item keeps its " + what + "s exactly", **diff)
    return _result(rule, UNKNOWN, moved + "; whether the item is used is not known ("
                   + (usage.get("verdict") or "no where-used answer") + ")", **diff)


def check_used_pins_unchanged(rule: Rule, snap: dict) -> dict:
    return _against_server(rule, snap, "pin", snap.get("pins") or [], "designator", _PIN_KEYS,
                           float(_params(rule)["tol_mil"]))


def check_used_pads_unchanged(rule: Rule, snap: dict) -> dict:
    return _against_server(rule, snap, "pad", snap.get("pads") or [], "name", _PAD_KEYS,
                           float(_params(rule)["tol_mm"]))


CHECKS: dict[str, Callable[[Rule, dict], dict]] = {
    "footprint.designator-string": check_designator,
    "footprint.silk-not-on-pads": check_silk_on_pads,
    "footprint.mm-on-grid": check_grid,
    "footprint.pin1-assembly-marker": check_pin1_assembly,
    "footprint.silk-pin1-dot": check_silk_dot,
    "model3d.linked": check_model3d,
    "symbol.pin-description": check_pin_description,
    "symbol.pin-color": check_pin_color,
    "symbol.pin-length": check_pin_length,
    "symbol.pins-on-grid": check_pins_on_grid,
    "symbol.pins-match-table": check_pins_match_table,
    "symbol.no-overlaps": check_symbol_overlaps,
    "symbol.used-pins-unchanged": check_used_pins_unchanged,
    "footprint.no-overlaps": check_footprint_overlaps,
    "footprint.used-pads-unchanged": check_used_pads_unchanged,
}

#: Which kind of item each automatic check reads.
CHECK_KIND = {rid: ("symbol" if rid.startswith("symbol.") else "footprint") for rid in CHECKS}


def default_rules(kind: str) -> list[Rule]:
    """The automatic checks that need no house values, for an installation
    without the skills rules files."""
    return [Rule(id=rid) for rid, k in CHECK_KIND.items()
            if k == kind and rid in ("footprint.designator-string",
                                     "footprint.silk-not-on-pads", "model3d.linked",
                                     "symbol.pin-description", "symbol.pin-color",
                                     "symbol.pins-on-grid", "symbol.no-overlaps",
                                     "footprint.no-overlaps")]


def verify(kind: str, snapshot: dict, rules: Iterable[Rule]) -> dict:
    """Run every rule that applies to ``kind`` ("footprint" or "symbol")
    against a snapshot; return results and a verdict. A rule without an
    automatic check is listed as manual."""
    results, manual = [], []
    for rule in rules:
        if rule.applies_to and kind not in rule.applies_to and \
                not (kind == "footprint" and "model3d" in rule.applies_to):
            continue
        if rule.id in PRESAVE_ONLY and "server" not in snapshot:
            continue  # lib_presave_check's own; the rules gate asks for it
        check = CHECKS.get(rule.id)
        if check is None or CHECK_KIND.get(rule.id) != kind:
            if not rule.applies_to or kind in rule.applies_to:
                manual.append({"rule": rule.id, "severity": rule.severity, "text": rule.rule})
            continue
        try:
            results.append(check(rule, snapshot))
        except (KeyError, TypeError, ValueError) as exc:
            results.append(_result(rule, UNKNOWN, f"check could not run: {exc}"))
    failed_must = [r for r in results if r["status"] == FAIL and r["severity"] == "must"]
    failed = [r for r in results if r["status"] == FAIL]
    unknown = [r for r in results if r["status"] == UNKNOWN]
    verdict = ("fail" if failed_must else "warn" if failed or unknown else "pass")
    return {"kind": kind, "verdict": verdict,
            "summary": {"pass": sum(r["status"] == PASS for r in results),
                        "fail": len(failed), "unknown": len(unknown), "manual": len(manual)},
            "results": results, "manual": manual}
