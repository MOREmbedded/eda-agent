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
}

#: Rules the rules gate takes only from an automatic check: a verdict typed
#: by the agent ("pass") does not count for them. The .Designator was
#: handed over left-bottom justified, with the rule "answered", three
#: times.
AUTOMATIC_ONLY = frozenset({"footprint.designator-string"})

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
#: starts left of and below its Location, per mm of text height. Altium's
#: API gives that corner as XLocation / YLocation, never the Location the
#: Properties panel shows. Read live on AD 26.12 and in 33 library files.
_DESIGNATOR_CORNER = (4.998387, 0.333225)


def designator_location(row: dict) -> tuple[Optional[tuple[float, float]], str]:
    """The Location (mm) the Properties panel shows for a
    ``.Designator``, worked out from the corner the API gives, and "" ; or
    (None, why it cannot be worked out)."""
    x, y = _f(row.get("x")), _f(row.get("y"))
    if x is None or y is None:
        return None, "position not read"
    just = _f(row.get("justification"))
    # A Frame's Location is its corner; a String's is with none or bottom left.
    if _bool(row.get("multiline")) or just in (0, 3):
        return (x, y), ""
    if just != 5:
        return None, "no known corner for this justification"
    height = _f(row.get("height"))
    if not height:
        return None, "text height not read"
    if _f(row.get("text_kind")) or (_f(row.get("font_id")) or 1) != 1:
        return None, ("its font is not the default stroke font, so the corner Altium gives "
                      "does not tell where the centre is")
    if _bool(row.get("mirrored")):
        return None, "it is mirrored"
    angle = math.radians(_f(row.get("rotation")) or 0.0)
    dx, dy = _DESIGNATOR_CORNER[0] * height, _DESIGNATOR_CORNER[1] * height
    return (x + dx * math.cos(angle) - dy * math.sin(angle),
            y + dx * math.sin(angle) + dy * math.cos(angle)), ""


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
                                     "symbol.pins-on-grid")]


def verify(kind: str, snapshot: dict, rules: Iterable[Rule]) -> dict:
    """Run every rule that applies to ``kind`` ("footprint" or "symbol")
    against a snapshot; return results and a verdict. A rule without an
    automatic check is listed as manual."""
    results, manual = [], []
    for rule in rules:
        if rule.applies_to and kind not in rule.applies_to and \
                not (kind == "footprint" and "model3d" in rule.applies_to):
            continue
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
