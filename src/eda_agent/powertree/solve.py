# SPDX-License-Identifier: Apache-2.0
"""Voltages, currents and losses of a power tree in every mode.

Each mode is solved four times. ``typ``: nominal voltages, typical
currents. ``low``: sources at their minimum and every load at its maximum,
which gives the highest currents and the lowest voltages. ``high``: the
same loads with sources at their maximum, which gives the highest LDO
loss. ``idle``: no load at the maximum voltage, the highest a rail goes.

The worst cases are bounds: a regulator's input power is taken at the top
of its output tolerance while the parts it feeds see the bottom.

Voltages run from the sources down and currents from the loads up; the two
passes repeat until they agree, as constant-power loads behind a
resistance need.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from .model import Part, Tree

_PASSES, _SETTLED = 2000, 1e-10


class Collapse(Exception):
    """The feeding resistance cannot deliver the power asked of a rail."""

    def __init__(self, rail: str):
        super().__init__(rail)
        self.rail = rail


def efficiency(points: list[tuple[float, float]], i: float) -> float:
    """Percent at ``i``, straight between points on a log current axis and
    held at the ends."""
    if i <= points[0][0]:
        return points[0][1]
    for (i0, e0), (i1, e1) in zip(points, points[1:]):
        if i <= i1:
            t = (math.log(i / i0) / math.log(i1 / i0)) if i0 > 0 else (i - i0) / (i1 - i0)
            return e0 + t * (e1 - e0)
    return points[-1][1]


def converter_loss(p: Part, points: list, v: float, i: float, derate: float) -> float:
    """Loss of one converter output. Below a curve's first point the loss
    stays what it was there, unless a quiescent current says better."""
    if i <= 0 and (p.iq > 0 or len(points) < 2):
        return 0.0
    at = max(i, points[0][0]) if p.iq <= 0 and len(points) > 1 else i
    eff = max(1.0, efficiency(points, at) - derate)
    return v * at * (100.0 / eff - 1.0)


def _load_amount(p: Part, mode: str, case: str) -> float:
    if case == "idle":
        return 0.0
    first, second = (p.i, p.i_peak) if case == "typ" else (p.i_peak, p.i)
    got = first[mode] if first[mode] is not None else second[mode]
    return got or 0.0


def solve_case(tree: Tree, mode: str, case: str) -> dict[str, Any]:
    """One operating point: ``v`` and ``i`` per rail; ``iin``, ``loss`` and
    ``vin`` per part. A part that is off, or fed by one, has vin or v 0.
    ``peak`` is ``typ`` with every load at its maximum."""
    order = tree.ordered()
    pick = {"typ": "v", "peak": "v", "low": "v_min", "high": "v_max", "idle": "v_max"}[case]
    v: dict[str, float] = {}
    i = {rail: 0.0 for p in order for rail in p.rails}
    iin: dict[str, float] = {}
    loss: dict[str, float] = {}
    vin: dict[str, float] = {}

    def forward() -> None:
        for p in order:
            off = mode in p.off_in
            vi = vin[p.id] = v.get(p.feeds.get(mode, ""), 0.0) if p.kind != "source" else 0.0
            for o in p.outputs:
                if off or (p.kind != "source" and vi <= 0):
                    v[o.rail] = 0.0
                    continue
                if p.kind == "source":
                    out = getattr(o, pick) - p.r * i[o.rail]
                elif p.kind == "series":
                    out = vi - (p.drop if i[o.rail] > 0 else 0.0) - p.r * i[o.rail]
                elif p.kind == "ldo":
                    out = min(getattr(o, pick), max(vi - p.dropout, 0.0))
                else:
                    out = getattr(o, pick)
                if out <= 0:
                    raise Collapse(o.rail)
                v[o.rail] = out

    def backward() -> float:
        need = dict.fromkeys(i, 0.0)
        for p in reversed(order):
            vi, off = vin[p.id], mode in p.off_in
            draw = lost = 0.0
            if p.kind == "source":
                rail = p.rails[0]
                draw, lost = need[rail], p.r * need[rail] ** 2
            elif vi <= 0:
                pass
            elif off:
                draw = p.i_off
                lost = vi * draw
            elif p.kind == "load":
                amount = _load_amount(p, mode, case)
                draw = amount / vi if p.constant_power else amount
            elif p.kind == "series":
                draw = need[p.rails[0]]
                lost = draw * (vi - v[p.rails[0]])
            elif p.kind == "ldo":
                o = p.outputs[0]
                draw = need[o.rail] + p.iq
                bottom = min(o.v_min, v[o.rail]) if case == "high" else v[o.rail]
                lost = need[o.rail] * (vi - bottom) + vi * p.iq
            else:
                power = 0.0
                for o in p.outputs:
                    vo = v[o.rail] if case in ("typ", "peak") else o.v_max
                    derate = 0.0 if case == "typ" else p.eff_tol
                    one = converter_loss(p, o.eff, vo, need[o.rail], derate)
                    power += vo * need[o.rail] + one
                    lost += one
                lost += vi * p.iq
                draw = power / vi + p.iq
            iin[p.id], loss[p.id] = draw, lost
            if p.feeds.get(mode):
                need[p.feeds[mode]] += draw
        moved = max((abs(need[r] - i[r]) / max(abs(need[r]), 1e-15) for r in i), default=0.0)
        i.update(need)
        return moved

    for _ in range(_PASSES):
        forward()
        if backward() < _SETTLED:
            break
    else:
        resistive = [r for p in order if p.r > 0 for r in p.rails]
        raise Collapse(resistive[0] if resistive else order[0].id)
    forward()
    return {"v": v, "i": i, "iin": iin, "loss": loss, "vin": vin}


class _Findings:
    """One line per part and check, with the worst mode's figures."""

    def __init__(self) -> None:
        self.rows: dict[tuple, dict[str, Any]] = {}

    def add(self, level: str, part: str, check: str, mode: str, size: float, text: str) -> None:
        key = (part, check)
        row = self.rows.setdefault(key, {"modes": [], "size": -math.inf, "level": level})
        row["modes"].append(mode)
        if size > row["size"]:
            row.update(size=size, text=text)
        if level == "error":
            row["level"] = level

    def listed(self) -> list[dict[str, Any]]:
        rows = [{"level": r["level"], "part": k[0], "check": k[1], "text": r["text"],
                 "modes": r["modes"]} for k, r in self.rows.items()]
        return sorted(rows, key=lambda r: (r["level"] != "error", r["part"], r["check"]))


def _g(x: float) -> str:
    return f"{x:.4g}"


def _check_part(tree: Tree, p: Part, mode: str, low: dict, high: dict, idle: dict,
                tj: Optional[float], out: _Findings) -> None:
    room = 1.0 - tree.margin_pct / 100.0
    vmin, vmax = low["vin"][p.id], idle["vin"][p.id]
    limits = [(p.i_max, max(low["i"][r] for r in p.rails), "")] if p.rails else []
    if p.kind in ("converter", "ldo"):
        limits = [(o.i_max, max(low["i"][o.rail], high["i"][o.rail]), o.rail)
                  for o in p.outputs]
    for limit, amps, rail in limits:
        if limit is None or amps <= limit * room:
            continue
        over = amps > limit
        out.add("error" if over else "warning", p.id, f"current {rail}".strip(), mode,
                amps / limit if limit else math.inf,
                f"carries up to {_g(amps)} A, " + (
                    f"over its {_g(limit)} A limit" if over else
                    f"{100 * amps / limit:.0f} % of its {_g(limit)} A limit "
                    f"(the margin asked for is {tree.margin_pct:g} %)"))
    lost = max(low["loss"][p.id], high["loss"][p.id])
    if p.p_max is not None and p.kind == "series" and lost > p.p_max * room:
        out.add("error" if lost > p.p_max else "warning", p.id, "power", mode, lost,
                f"loses up to {_g(lost)} W, rated {_g(p.p_max)} W")
    if tj is not None and tj > p.tj_max:
        out.add("error", p.id, "temperature", mode, tj,
                f"junction reaches {tj:.0f} C at {tree.ambient_c:g} C ambient, "
                f"limit {p.tj_max:g} C")
    if p.kind not in ("converter", "ldo") or vmin <= 0:
        return
    if p.vin_min is not None and vmin < p.vin_min * (1 - 1e-9):
        out.add("error", p.id, "input low", mode, p.vin_min - vmin,
                f"input falls to {_g(vmin)} V, it needs {_g(p.vin_min)} V")
    if p.vin_max is not None and vmax > p.vin_max * (1 + 1e-9):
        out.add("error", p.id, "input high", mode, vmax - p.vin_max,
                f"input rises to {_g(vmax)} V, it takes {_g(p.vin_max)} V")
    o = p.outputs[0]
    if p.kind == "ldo" and vmin - p.dropout < o.v_max * (1 - 1e-9):
        short = o.v_max + p.dropout - vmin
        out.add("error" if vmin - p.dropout < o.v_min * (1 - 1e-9) else "warning",
                p.id, "dropout", mode, short,
                f"input falls to {_g(vmin)} V; {_g(o.v_max)} V out with {_g(p.dropout)} V "
                f"dropout needs {_g(o.v_max + p.dropout)} V")
    for o in p.outputs:
        if p.topology == "buck" and vmin <= o.v_max:
            out.add("error", p.id, "topology", mode, o.v_max - vmin,
                    f"a buck cannot make {_g(o.v)} V from an input that falls to {_g(vmin)} V")
        if p.topology == "boost" and vmax >= o.v_min:
            out.add("error", p.id, "topology", mode, vmax - o.v_min,
                    f"a boost cannot hold {_g(o.v)} V with an input that rises to {_g(vmax)} V")


def _part_row(tree: Tree, p: Part, mode: str, typ: dict, low: dict, high: dict,
              idle: dict) -> dict[str, Any]:
    fed = p.kind == "source" or typ["vin"][p.id] > 0
    row: dict[str, Any] = {"id": p.id, "kind": p.kind, "on": fed and mode not in p.off_in}
    if p.kind != "source":
        row.update(rail=p.feeds.get(mode, ""), vin=typ["vin"][p.id], vin_min=low["vin"][p.id],
                   vin_max=idle["vin"][p.id], iin=typ["iin"][p.id],
                   iin_max=max(low["iin"][p.id], high["iin"][p.id]))
    if p.kind == "load":
        row["p"] = row["vin"] * row["iin"]
        row["p_max"] = max(c["vin"][p.id] * c["iin"][p.id] for c in (low, high))
        return row
    row["loss"] = typ["loss"][p.id]
    row["loss_max"] = max(low["loss"][p.id], high["loss"][p.id])
    row["outputs"] = [{
        "rail": o.rail, "sign": -1 if o.negative else 1, "v": typ["v"][o.rail],
        "v_min": low["v"][o.rail], "v_max": idle["v"][o.rail], "i": typ["i"][o.rail],
        "i_max": max(low["i"][o.rail], high["i"][o.rail]), "limit": o.i_max or p.i_max}
        for o in p.outputs]
    given = sum(o["v"] * o["i"] for o in row["outputs"])
    taken = given + row["loss"]
    row["eff_pct"] = 100.0 * given / taken if taken > 0 else None
    if p.theta_ja is not None:
        row["tj_max"] = tree.ambient_c + p.theta_ja * row["loss_max"]
    return row


def _totals(tree: Tree, mode: str, typ: dict, low: dict, high: dict) -> dict[str, Any]:
    out: dict[str, Any] = {"sources": []}
    for p in tree.parts:
        if p.kind != "source":
            continue
        o, on = p.outputs[0], mode not in p.off_in
        out["sources"].append({
            "id": p.id, "i": typ["i"][o.rail], "p": o.v * typ["i"][o.rail] if on else 0.0,
            "i_max": max(low["i"][o.rail], high["i"][o.rail]),
            "p_max": max(o.v_min * low["i"][o.rail], o.v_max * high["i"][o.rail])})
    loads = [p for p in tree.parts if p.kind == "load"]
    out["p_in"] = sum(s["p"] for s in out["sources"])
    out["p_in_max"] = sum(s["p_max"] for s in out["sources"])
    out["p_loads"] = sum(typ["vin"][p.id] * typ["iin"][p.id] for p in loads)
    out["loss"] = out["p_in"] - out["p_loads"]
    out["eff_pct"] = 100.0 * out["p_loads"] / out["p_in"] if out["p_in"] > 0 else None
    return out


def _averages(tree: Tree, modes: dict[str, dict]) -> Optional[dict[str, Any]]:
    """Power and battery life over the modes' shares of the time."""
    used = {m: s for m, s in tree.shares.items() if s > 0}
    if not used or any("totals" not in modes[m] for m in used):
        return None
    out: dict[str, Any] = {"shares": used, "sources": []}
    out["p_in"] = sum(s * modes[m]["totals"]["p_in"] for m, s in used.items())
    for k, p in enumerate(q for q in tree.parts if q.kind == "source"):
        rows = {m: modes[m]["totals"]["sources"][k] for m in used}
        i, i_max = (sum(used[m] * rows[m][key] for m in used) for key in ("i", "i_max"))
        row = {"id": p.id, "i": i, "i_max": i_max}
        if p.capacity_ah:
            row["life_h"] = p.capacity_ah / i if i > 0 else None
            row["life_min_h"] = p.capacity_ah / i_max if i_max > 0 else None
        out["sources"].append(row)
    return out


def _sizing(tree: Tree, modes: dict[str, dict]) -> list[dict[str, Any]]:
    """Per output the worst of all modes: what the part must be rated for."""
    out = []
    room = 1.0 - tree.margin_pct / 100.0
    solved = {m: {r["id"]: r for r in body["parts"]} for m, body in modes.items()
              if "parts" in body}
    for p in tree.parts:
        rows = {m: got[p.id] for m, got in solved.items() if got[p.id]["on"]}
        if p.kind == "load" or not rows:
            continue
        for k, o in enumerate(p.outputs):
            worst = max(rows, key=lambda m: rows[m]["outputs"][k]["i_max"])
            outs = [r["outputs"][k] for r in rows.values()]
            amps = rows[worst]["outputs"][k]["i_max"]
            limit = outs[0]["limit"]
            row = {"id": p.id, "rail": o.rail, "worst_mode": worst, "i_max": amps,
                   "v_min": min(x["v_min"] for x in outs), "v_max": max(x["v_max"] for x in outs),
                   "loss_max": max(r["loss_max"] for r in rows.values()), "limit": limit,
                   "used_pct": 100.0 * amps / limit if limit else None,
                   "rating_needed": amps / room if room > 0 else None}
            if p.kind != "source":
                row["vin_min"] = min(r["vin_min"] for r in rows.values())
                row["vin_max"] = max(r["vin_max"] for r in rows.values())
            if p.theta_ja is not None:
                row["tj_max"] = max(r["tj_max"] for r in rows.values())
            out.append(row)
    return out


def solve_tree(tree: Tree) -> dict[str, Any]:
    """Every mode solved and checked. SI units; voltages are magnitudes,
    ``sign`` says which rails are negative."""
    found = _Findings()
    modes: dict[str, dict[str, Any]] = {}
    unknown: dict[str, list[str]] = {}
    notes = list(tree.notes)
    for p in tree.parts:
        if p.kind != "load":
            continue
        blank = [m for m in tree.modes if p.i[m] is None and p.i_peak[m] is None
                 and m not in p.off_in]
        if blank:
            unknown[p.id] = blank
        if any(p.i[m] is not None and p.i_peak[m] is None for m in tree.modes):
            notes.append(f"{p.id}: no maximum given, so its typical figure is the maximum too")
        if any(p.i[m] is None and p.i_peak[m] is not None for m in tree.modes):
            notes.append(f"{p.id}: no typical figure given, so its maximum is used for both")
    for mode in tree.modes:
        try:
            cases = {c: solve_case(tree, mode, c) for c in ("typ", "low", "high", "idle")}
        except Collapse as exc:
            found.add("error", exc.rail, "collapse", mode, 0.0,
                      "the resistance feeding this rail cannot deliver the power asked of it")
            modes[mode] = {"solved": False}
            continue
        typ, low, high, idle = (cases[c] for c in ("typ", "low", "high", "idle"))
        rows = [_part_row(tree, p, mode, typ, low, high, idle) for p in tree.parts]
        for p, row in zip(tree.parts, rows):
            if row["on"] and p.kind != "load":
                _check_part(tree, p, mode, low, high, idle, row.get("tj_max"), found)
            elif p.kind == "load":
                wanted = max(p.i[mode] or 0.0, p.i_peak[mode] or 0.0)
                if not row["on"]:
                    if wanted and mode not in p.off_in:
                        found.add("warning", p.id, "unpowered", mode, wanted,
                                  f"has a current in this mode but its rail {row['rail']} is off")
                    continue
                if p.v_need_min is not None and row["vin_min"] < p.v_need_min * (1 - 1e-9):
                    found.add("error", p.id, "supply low", mode, p.v_need_min - row["vin_min"],
                              f"{row['rail']} falls to {_g(row['vin_min'])} V, "
                              f"it needs {_g(p.v_need_min)} V")
                if p.v_need_max is not None and row["vin_max"] > p.v_need_max * (1 + 1e-9):
                    found.add("error", p.id, "supply high", mode, row["vin_max"] - p.v_need_max,
                              f"{row['rail']} rises to {_g(row['vin_max'])} V, "
                              f"it takes {_g(p.v_need_max)} V")
        modes[mode] = {"solved": True, "totals": _totals(tree, mode, typ, low, high),
                       "parts": rows}
    solved = {m: b["totals"] for m, b in modes.items() if b["solved"]}
    findings = found.listed()
    out: dict[str, Any] = {
        "name": tree.name, "modes": modes, "sizing": _sizing(tree, modes),
        "findings": findings, "unknown_loads": unknown, "notes": notes,
        "complete": not unknown and len(solved) == len(tree.modes),
        "pass": None if unknown else not any(f["level"] == "error" for f in findings)}
    if solved:
        out["lowest_mode"] = min(solved, key=lambda m: solved[m]["p_in"])
        out["highest_mode"] = max(solved, key=lambda m: solved[m]["p_in_max"])
    average = _averages(tree, modes)
    if average:
        out["average"] = average
    return out
