# SPDX-License-Identifier: Apache-2.0
"""The block diagram of one mode as an SVG: every part a box, every rail a
line with its voltage and current, and the figures of all modes below."""

from __future__ import annotations

from html import escape
from typing import Any, Optional

from .layout import boxes_of, place
from .model import Part, Tree

_W, _H, _PITCH = 172, 70, 88        # box width, height; distance between rows
_GAP, _LANE = 206, 9                # room between columns for a rail's label
_LEFT, _TOP = 28, 132
_FILL = {"source": "#dff1e4", "converter": "#dbe9fb", "ldo": "#fdebd0",
         "series": "#ececf1", "load": "#f8e0e6"}
_EDGE = {"source": "#2e7d4f", "converter": "#2f6db5", "ldo": "#b8741a",
         "series": "#6b6f80", "load": "#b04a68"}
_WORD = {"source": "Source", "converter": "Converter", "ldo": "LDO", "series": "Series",
         "load": "Load"}
_INK, _DIM, _BAD, _WARN = "#1d2230", "#5d6475", "#c62828", "#b26a00"


def eng(x: Optional[float], unit: str) -> str:
    """Three figures with a prefix: 35 mA, 4.2 uA, 1.51 W."""
    if x is None:
        return "?"
    if x == 0:
        return f"0 {unit}"
    a = abs(x)
    if a < 1e-9:
        return f"<1 n{unit}"
    for scale, prefix in ((1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")):
        if a >= scale * 0.9995 or prefix == "n":
            return f"{float(f'{x / scale:.3g}'):g} {prefix}{unit}"
    raise AssertionError("the loop ends at n")


def volts(x: float, sign: int = 1) -> str:
    return f"{'-' if sign < 0 else ''}{float(f'{x:.4g}'):g}"


def hours(h: Optional[float]) -> str:
    if h is None:
        return "-"
    return f"{h:.3g} h" if h < 72 else f"{h / 24:.3g} days"


def _fit(text: str, width: float, size: float) -> str:
    room = max(3, int(width / (size * 0.56)))
    return text if len(text) <= room else text[:room - 1].rstrip() + "\u2026"


class _Svg:
    def __init__(self) -> None:
        self.out: list[str] = []

    def text(self, x: float, y: float, s: str, size: float = 12, color: str = _INK,
             bold: bool = False, anchor: str = "start", width: float = 0) -> None:
        s = _fit(s, width, size) if width else s
        self.out.append(f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" fill="{color}"'
                        + (' font-weight="600"' if bold else "")
                        + (f' text-anchor="{anchor}"' if anchor != "start" else "")
                        + f">{escape(s)}</text>")

    def rect(self, x: float, y: float, w: float, h: float, fill: str, edge: str = "none",
             width: float = 1, r: float = 6, dash: str = "") -> None:
        self.out.append(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{r:g}" '
                        f'fill="{fill}" stroke="{edge}" stroke-width="{width:g}"'
                        + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")

    def line(self, points: list[tuple[float, float]], color: str, dash: str = "",
             width: float = 1.8) -> None:
        path = " ".join(f"{x:g},{y:g}" for x, y in points)
        self.out.append(f'<polyline points="{path}" fill="none" stroke="{color}" '
                        f'stroke-width="{width:g}" stroke-linejoin="round"'
                        + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")


def _box_text(p: Part, row: dict[str, Any], mode: str) -> list[str]:
    """The lines under a box's name."""
    first = p.part or p.name or (p.topology.capitalize() if p.topology else _WORD[p.kind])
    if not row["on"]:
        return [first, "off" + (f", draws {eng(p.i_off, 'A')}" if p.i_off else "")]
    if p.kind == "load":
        known = p.i[mode] is not None or p.i_peak[mode] is not None
        return [f"{eng(row['iin'], 'A')}, max {eng(row['iin_max'], 'A')}" if known
                else "current not known", f"{eng(row['p'], 'W')}, max {eng(row['p_max'], 'W')}"]
    if p.kind == "source":
        o = p.outputs[0]
        spread = "" if o.v_min == o.v_max else f"{volts(o.v_min)} to {volts(o.v_max)} V"
        return [first, spread or f"{volts(o.v)} V"]
    lost = f"loss {eng(row['loss'], 'W')}, max {eng(row['loss_max'], 'W')}"
    if p.kind == "converter" and row["eff_pct"] is not None and row["outputs"][0]["i"] > 0:
        first = f"{first} · {row['eff_pct']:.0f} %"
    elif row.get("tj_max") is not None:
        first = f"{first} · Tj {row['tj_max']:.0f} °C"
    return [first, lost]


def _mode_table(s: _Svg, result: dict[str, Any], shown: str, x: float, y: float) -> float:
    """Every mode in one table; returns the y below it."""
    heads = [("Mode", 0), ("Input power", 230), ("Max input power", 350),
             ("Input current", 480), ("Max input current", 620), ("Efficiency", 720)]
    s.text(x, y, "All modes", 13, bold=True)
    y += 22
    for name, dx in heads:
        s.text(x + dx, y, name, 11, _DIM, anchor="end" if dx else "start")
    y += 6
    for mode, body in result["modes"].items():
        s.line([(x, y), (x + 730, y)], "#d9dce5", width=1)
        y += 17
        s.text(x, y, mode + (" (shown)" if mode == shown else ""), 12, bold=mode == shown,
               width=140)
        if not body["solved"]:
            s.text(x + 230, y, "a rail collapses", 12, _BAD, anchor="end")
            y += 6
            continue
        t = body["totals"]
        cells = [eng(t["p_in"], "W"), eng(t["p_in_max"], "W"),
                 eng(sum(q["i"] for q in t["sources"]), "A"),
                 eng(sum(q["i_max"] for q in t["sources"]), "A"),
                 f"{t['eff_pct']:.1f} %" if t["eff_pct"] is not None else "-"]
        for cell, (_, dx) in zip(cells, heads[1:]):
            s.text(x + dx, y, cell, 12, anchor="end")
        y += 6
    average = result.get("average")
    if average:
        y += 18
        lives = [f"{q['id']} lasts {hours(q['life_h'])} ({hours(q['life_min_h'])} at maximum "
                 "currents)" for q in average["sources"] if "life_h" in q]
        s.text(x, y, "; ".join([f"Average over the modes: {eng(average['p_in'], 'W')}", *lives]), 12)
    return y + 10


def draw(tree: Tree, result: dict[str, Any], mode: str) -> str:
    """The diagram of ``mode`` with its totals above and all modes below."""
    body = result["modes"][mode]
    boxes = boxes_of(tree, mode)
    cols, rows = place(boxes)
    by_id = {p.id: p for p in tree.parts}
    row_of = {r["id"]: r for r in body.get("parts", [])}
    marks: dict[str, str] = {}
    for f in result["findings"]:
        if mode in f["modes"] and marks.get(f["part"]) != "error":
            marks[f["part"]] = f["level"]
    s = _Svg()

    def at(col: int, row: float) -> tuple[float, float]:
        return _LEFT + col * (_W + _GAP), _TOP + _H / 2 + row * _PITCH

    entry = {b.id: at(b.col, b.row) for b in boxes}
    if body["solved"]:
        for b in boxes:
            x0 = entry[b.id][0] + _W
            row = row_of[b.id]
            n = len(b.rails)
            for k, rail in enumerate(b.rails):
                o = row["outputs"][k]
                y0 = at(0, b.out_rows[k])[1]
                live = o["v"] > 0
                color, dash = (_EDGE[by_id[b.id].kind], "") if live else ("#aab0bf", "5 4")
                ends = [entry[c.id] for c in boxes if c.feed == rail]
                lane = x0 + _GAP - 18 - _LANE * (n - 1 - k)
                s.line([(x0, y0), (lane if ends else x0 + 60, y0)], color, dash)
                ys = [y for _, y in ends] + [y0]
                if ends and max(ys) > min(ys):
                    s.line([(lane, min(ys)), (lane, max(ys))], color, dash)
                for x1, y1 in ends:
                    s.line([(lane, y1), (x1, y1)], color, dash)
                    s.out.append(f'<path d="M{x1:g},{y1:g} l-7,-4 v8 z" fill="{color}"/>')
                room = _GAP - 34 - _LANE * (n - 1)
                s.text(x0 + 8, y0 - 20, rail, 13, _INK if live else _DIM, True, width=room)
                if not live:
                    s.text(x0 + 8, y0 - 6, "off", 11, _DIM)
                    continue
                span = f"{volts(o['v'], o['sign'])} V"
                if o["v_max"] - o["v_min"] > 5e-4 * o["v"]:
                    span += f" ({volts(o['v_min'])} to {volts(o['v_max'])})"
                s.text(x0 + 8, y0 - 6, span, 11, width=room)
                s.text(x0 + 8, y0 + 14, f"{eng(o['i'], 'A')}, max {eng(o['i_max'], 'A')}", 11,
                       _INK, width=room)
    for b in boxes:
        p = by_id[b.id]
        x, yc = entry[b.id]
        half = _H / 2 + (b.out_rows[-1] - b.out_rows[0]) * _PITCH / 2 if b.rails else _H / 2
        top = yc - half
        row = row_of.get(b.id) or {"on": True}
        on = row["on"]
        edge = {"error": _BAD, "warning": _WARN}.get(marks.get(p.id, ""), _EDGE[p.kind])
        s.rect(x, top, _W, 2 * half, _FILL[p.kind] if on else "#f5f6f9", edge if on else "#aab0bf",
               2.4 if p.id in marks else 1.3, dash="" if on else "5 4")
        y = yc - _H / 2 + 20
        s.text(x + 10, y, p.id, 13, _INK if on else _DIM, True, width=_W - 20)
        if not body["solved"]:
            continue
        for k, line in enumerate(_box_text(p, row, mode)):
            s.text(x + 10, y + 16 * (k + 1), line, 11, _DIM, width=_W - 18)
        used = [o["i_max"] / o["limit"] for o in row.get("outputs", []) if o["limit"]]
        if on and used:
            share = max(used)
            s.rect(x + 10, y + 40, _W - 64, 4, "#ffffff", "#c3c8d4", 0.8, 2)
            s.rect(x + 10, y + 40, (_W - 64) * min(share, 1.0), 4, edge, r=2)
            s.text(x + _W - 8, y + 45, f"{100 * share:.0f} %", 10, _DIM, anchor="end")

    s.text(_LEFT, 36, tree.name, 20, bold=True)
    s.text(_LEFT, 58, f"Mode: {mode}", 13, _DIM)
    if body["solved"]:
        t = body["totals"]
        tiles = [("Input power", eng(t["p_in"], "W")), ("Max input power", eng(t["p_in_max"], "W")),
                 ("Max input current", eng(sum(q["i_max"] for q in t["sources"]), "A")),
                 ("Lost in the supply", eng(t["loss"], "W")),
                 ("Efficiency", f"{t['eff_pct']:.1f} %" if t["eff_pct"] is not None else "-")]
        for k, (name, value) in enumerate(tiles):
            s.text(_LEFT + 135 * k, 84, name, 11, _DIM)
            s.text(_LEFT + 135 * k, 104, value, 16, bold=True)
    width = max(_LEFT * 2 + cols * _W + (cols - 1) * _GAP, 800)
    y = _TOP + rows * _PITCH + 26
    y = _mode_table(s, result, mode, _LEFT, y)
    here = [f for f in result["findings"] if mode in f["modes"]]
    if here or result["unknown_loads"]:
        y += 22
        s.text(_LEFT, y, "To look at", 13, bold=True)
        for f in here:
            y += 18
            s.text(_LEFT, y, f"{f['part']}: {f['text']}", 12,
                   _BAD if f["level"] == "error" else _WARN, width=width - 2 * _LEFT)
        blank = [p for p, modes in result["unknown_loads"].items() if mode in modes]
        if blank:
            y += 18
            s.text(_LEFT, y, "No current given, so counted as 0: " + ", ".join(blank), 12, _WARN,
                   width=width - 2 * _LEFT)
    height = y + 26
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" '
            'font-family="Segoe UI, Helvetica, Arial, sans-serif">'
            f'<rect width="{width:g}" height="{height:g}" fill="#ffffff"/>'
            + "".join(s.out) + "</svg>\n")
