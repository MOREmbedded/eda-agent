# SPDX-License-Identifier: Apache-2.0
"""LTpowerPlanner III project files (.ltp3), read and written.

The file is plain text: ``<Tag> arguments`` lines and tab-indented
``Key : value`` lines, CRLF. A tab holds parts with their terminals, then
symbols, then wires; the parts a wire joins share its net number. A value
equal to the program's default is left out of the file, so a missing key
means that default. The format has no published specification: this
follows files the program saved, and the notes of the MIT-licensed
ltp3-mcp project (docs/POWER_TREE.md names both).

LTpowerPlanner holds one operating point per tab, so a tree with modes is
written as one tab per mode.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .layout import Box, place
from .model import Tree, TreeError
from .solve import Collapse, converter_loss, efficiency, solve_case

_LINE_BREAK = "*^!#"
#: The program's defaults for what a file leaves out.
_DEFAULT = {("Power", "Vout"): 12.0, ("Converter", "Vout"): 2.0, ("LDO", "Vout"): 1.0,
            ("Converter", "NomEff"): 90.0, ("Converter", "PeakEff"): 95.0,
            ("LDO", "Dropout"): 0.2, ("Resistor", "Resstnce"): 0.001,
            ("Load", "Inom"): 10.0, ("Load", "Ipeak"): 15.0}


# ------------------------------------------------------------------ reading
def _blocks(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in re.split(r"\r?\n", text):
        m = re.match(r"^<(\w+)>\s?(.*)$", line)
        if m:
            out.append({"tag": m.group(1), "args": m.group(2), "keys": {}})
            continue
        m = re.match(r"^\t(\w+)\s*: ?(.*)$", line)
        if m and out:
            out[-1]["keys"][m.group(1)] = m.group(2)
    return out


def _tabs(blocks: list[dict]) -> list[dict[str, Any]]:
    tabs: list[dict[str, Any]] = []
    for b in blocks:
        if b["tag"] == "Tabs":
            args = b["args"].split(", ", 2)
            tabs.append({"name": args[2].strip() if len(args) > 2 else "", "parts": [], "wires": []})
        elif not tabs:
            continue
        elif b["tag"] == "BPrt":
            kind, pid, _x, _y, name = (b["args"].split(", ", 4) + [""] * 5)[:5]
            tabs[-1]["parts"].append({"kind": kind, "pid": pid.strip(), "keys": b["keys"],
                                      "name": _plain(name) or f"{kind} {pid}", "terms": []})
        elif b["tag"] == "Term" and tabs[-1]["parts"]:
            kind, n = (b["args"].split(", ") + ["1"])[:2]
            tabs[-1]["parts"][-1]["terms"].append((kind, n.strip(), b["keys"]))
        elif b["tag"] == "Wire":
            tabs[-1]["wires"].append({"net": b["args"].split(", ")[-1].strip(), "keys": b["keys"]})
    return tabs


def _plain(text: str) -> str:
    return " ".join(text.replace(_LINE_BREAK, " ").split())


def _value(keys: dict, key: str, kind: str = "", unit: str = "") -> float | None:
    raw = (keys.get(key) or "").strip()
    if not raw:
        return _DEFAULT.get((kind, key))
    try:
        return float(raw) * 10.0 ** int(float(keys.get(unit) or 0) if unit else 0)
    except ValueError as exc:
        raise TreeError(f"{key} is {raw!r}, not a number") from exc


def _round(x: float) -> float:
    return float(f"{x:.12g}")


def read_ltp3(path: Any, tab: Any = None) -> dict[str, Any]:
    """``{"tree", "tabs", "tab", "notes"}`` from an .ltp3 or .ltp3t file.

    ``tab`` is a tab's name or its number from 1; the first otherwise. The
    tab becomes one mode, ``nominal``. The voltage range on a regulator's
    output is the part's adjustment range there, so it is not taken as a
    tolerance.
    """
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    tabs = _tabs(_blocks(text))
    names = [t["name"] for t in tabs]
    if not tabs:
        raise TreeError(f"{Path(path).name} is not an LTpowerPlanner III file")
    if tab in (None, ""):
        k = 0
    elif str(tab) in names:
        k = names.index(str(tab))
    elif str(tab).isdigit() and 1 <= int(tab) <= len(tabs):
        k = int(tab) - 1
    else:
        raise TreeError(f"no tab {tab!r}; the file has: {', '.join(names)}")
    t, notes = tabs[k], []

    net_at: dict[tuple, str] = {}
    joined: dict[str, str] = {}

    def root(net: str) -> str:
        while joined.get(net, net) != net:
            net = joined[net]
        return net

    for w in t["wires"]:
        for end in "SE":
            pid = w["keys"].get(f"{end}TermPID")
            if pid is not None:
                net_at[(pid.strip(), w["keys"].get(f"{end}TermTyp", "").strip(),
                        w["keys"].get(f"{end}TermNum", "1").strip())] = w["net"]
    label: dict[str, str] = {}
    by_label: dict[str, str] = {}
    for p in t["parts"]:
        if p["kind"] == "Net":
            for kind, n, _ in p["terms"]:
                net = net_at.get((p["pid"], kind, n))
                if net is None:
                    continue
                here, first = root(net), root(by_label.setdefault(p["name"], net))
                joined[here] = first
                label[first] = p["name"]

    counts: dict[str, int] = {}
    for p in t["parts"]:
        counts[p["name"]] = counts.get(p["name"], 0) + 1
    ids = {p["pid"]: p["name"] if counts[p["name"]] == 1 else f"{p['name']} #{p['pid']}"
           for p in t["parts"]}
    drivers: dict[str, list[str]] = {}
    rail: dict[tuple, str] = {}
    for p in t["parts"]:
        outs = [n for kind, n, _ in p["terms"] if kind == "Output"]
        for n in outs:
            net = net_at.get((p["pid"], "Output", n))
            own = ids[p["pid"]] if len(outs) == 1 else f"{ids[p['pid']]}.{n}"
            net = root(net) if net is not None else None
            rail[(p["pid"], n)] = label.get(net or "", own)
            if net is not None:
                drivers.setdefault(net, []).append(rail[(p["pid"], n)])
    clash = [sorted(set(d)) for d in drivers.values() if len(d) > 1]
    if clash:
        raise TreeError("several outputs drive one net, which this solver does not share between "
                        "them: " + "; ".join(", ".join(c) for c in clash))

    parts: list[dict[str, Any]] = []
    kinds = {"Power": "source", "Converter": "converter", "LDO": "ldo",
             "Resistor": "series", "Load": "load"}
    for p in t["parts"]:
        kind = kinds.get(p["kind"])
        if kind is None:
            continue
        me = ids[p["pid"]]
        row: dict[str, Any] = {"id": me, "kind": kind}
        if _plain(p["keys"].get("PartNumb", "")):
            row["part"] = _plain(p["keys"]["PartNumb"])
        ins = [(n, keys) for knd, n, keys in p["terms"] if knd == "Input"]
        outs = [(n, keys) for knd, n, keys in p["terms"] if knd == "Output"]
        feeds = [drivers.get(root(net), [""])[0] if (net := net_at.get((p["pid"], "Input", n)))
                 else "" for n, _ in ins]
        if kind == "source":
            keys = outs[0][1] if outs else {}
            v_min, v_max = _value(keys, "VoutMin"), _value(keys, "VoutMax")
            v = _value(keys, "Vout")
            if v is None:
                v = _DEFAULT[("Power", "Vout")]
                notes.append(f"{me}: the file gives no voltage; LTpowerPlanner's default, 12 V, "
                             "is used")
            row.update(rail=rail[(p["pid"], outs[0][0])] if outs else me, v=v)
            if v_min is not None and abs(v_min) <= abs(v):
                row["v_min"] = v_min
            if v_max is not None and abs(v_max) >= abs(v):
                row["v_max"] = v_max
            if keys.get("IoutMax"):
                row["i_max"] = _value(keys, "IoutMax")
            parts.append(row)
            continue
        if kind == "load":
            for k_in, (n, keys) in enumerate(ins):
                one = dict(row, **{"id": me if len(ins) == 1 else f"{me}.{n}"})
                if _plain(keys.get("Title", "")):
                    one["name"] = _plain(keys["Title"])
                if not feeds[k_in]:
                    notes.append(f"{one['id']}: not wired to a supply, left out")
                    continue
                one["from"] = feeds[k_in]
                nom = abs(_value(keys, "Inom", unit="InomU") or 0.0) if keys.get("Inom") else None
                peak = abs(_value(keys, "Ipeak", unit="IpeakU") or 0.0) if keys.get("Ipeak") else None
                if nom is None and peak is None:
                    use = "Inom" if keys.get("LoadType") == "False" else "Ipeak"
                    nom = _DEFAULT[("Load", use)]
                    notes.append(f"{one['id']}: the file gives no current; LTpowerPlanner's "
                                 f"default, {nom:g} A, is used")
                if nom is not None and peak is not None and peak < nom:
                    notes.append(f"{one['id']}: its peak current is below its nominal; the "
                                 "nominal is used for both")
                    peak = None
                if nom is not None:
                    one["i"] = _round(nom)
                if peak is not None:
                    one["i_max"] = _round(peak)
                parts.append(one)
            continue
        if not feeds or not feeds[0]:
            notes.append(f"{me}: its input is not wired to a supply, left out with what it feeds")
            continue
        row["from"] = feeds[0]
        if kind == "series":
            row.update(rail=rail[(p["pid"], outs[0][0])], r=_value(p["keys"], "Resstnce", "Resistor"))
            if p["keys"].get("PLossMax"):
                row["p_max"] = _value(p["keys"], "PLossMax")
            parts.append(row)
            continue
        for key, name in (("VinMin", "v_in_min"), ("VinMax", "v_in_max")):
            if ins[0][1].get(key):
                row[name] = abs(_value(ins[0][1], key) or 0.0)
        made = []
        for n, keys in outs:
            o: dict[str, Any] = {"rail": rail[(p["pid"], n)],
                                 "v_out": _value(keys, "Vout", p["kind"])}
            if keys.get("IoutMax"):
                o["i_max"] = _value(keys, "IoutMax")
            if kind == "converter":
                use = "PeakEff" if keys.get("EffType") == "True" else "NomEff"
                o["eff"] = _value(keys, use, "Converter")
                if keys.get("MatrixA") or keys.get("pLossSet"):
                    notes.append(f"{o['rail']}: its LTpowerCAD loss model is not read; "
                                 f"{o['eff']:g} % is used")
            made.append(o)
        if kind == "ldo":
            row["dropout"] = _value(outs[0][1], "Dropout", "LDO")
            ground = _value(p["keys"], "Ignd")
            if ground:
                row["iq"] = _round(ground * 1e-3)
                notes.append(f"{me}: ground current {ground:g} read as mA")
        if len(made) > 1 and kind == "ldo":
            for o in made:
                parts.append({**row, **o, "id": o["rail"]})
        elif len(made) == 1:
            parts.append({**row, **made[0]})
        else:
            parts.append({**row, "outputs": made})
    # What hung on a part left out has no supply either.
    while True:
        rails = {o["rail"] for p in parts for o in p.get("outputs", [p]) if "rail" in o}
        lost = [p for p in parts if "from" in p and p["from"] not in rails]
        if not lost:
            break
        notes += [f"{p['id']}: fed by a part that was left out" for p in lost]
        parts = [p for p in parts if p not in lost]
    title = Path(path).stem + (f" - {names[k]}" if len(tabs) > 1 else "")
    return {"tree": {"name": title, "modes": ["nominal"], "parts": parts},
            "tabs": names, "tab": names[k], "notes": notes}


# ------------------------------------------------------------------ writing
_COLOR = {"Power": "#00FFFFFF", "Converter": "#FFFFDAB9", "LDO": "#FFBDB76B",
          "Load": "#FFFFB6C1", "Resistor": "#FFFFFFFF"}
_WIDTH = {"Power": 80, "Converter": 120, "LDO": 120, "Load": 80, "Resistor": 80}
_COL, _ROW, _LANE = 230, 90, 15


def _num(x: float) -> str:
    """A number as the program writes it: 5.5, 1E-05."""
    s = f"{x:.10g}"
    return s.replace("e", "E")


def _key(key: str, value: Any) -> str:
    return f"\t{key:<8}: {value}"


def _clean(text: str) -> str:
    return " ".join(str(text).split())


class _Tab:
    """One mode of the tree at one operating point, as file lines."""

    def __init__(self, tree: Tree, mode: str, typical: bool):
        self.typical = typical
        self.next_id = 0
        self.parts: list[str] = []
        self.wires: list[str] = []
        at = solve_case(tree, mode, "typ" if typical else "peak")
        v, amps = at["v"], at["i"]
        self.boxes: list[Box] = []
        self.what: dict[str, dict[str, Any]] = {}
        sign = {o.rail: -1.0 if o.negative else 1.0 for p in tree.parts for o in p.outputs}
        for p in tree.parts:
            feed = p.feeds.get(mode, "")
            if mode in p.off_in or (p.kind != "source" and at["vin"][p.id] <= 0):
                if p.i_off and at["vin"][p.id] > 0:
                    self._add_load(f"{p.id} off", feed, sign[feed] * p.i_off, sign[feed] * p.i_off)
                continue
            if p.kind == "load":
                typ, top = p.i[mode], p.i_peak[mode]
                typ = typ if typ is not None else top or 0.0
                top = top if top is not None else typ
                if p.constant_power:
                    typ, top = typ / at["vin"][p.id], top / at["vin"][p.id]
                s = sign[feed]
                self._add_load(p.id, feed, s * typ, s * top)
                continue
            rails = p.rails
            if p.kind == "source" and p.r > 0:
                # The program's source is ideal: its resistance is a part.
                rails = [f"{p.id} ideal"]
                self._add(p.id, "", rails, "Power", p.part, v={rails[0]: p.outputs[0].v})
                self._add(f"{p.id} resistance", rails[0], p.rails, "Resistor", "", r=p.r)
            elif p.kind == "source":
                self._add(p.id, "", rails, "Power", p.part, v={rails[0]: v[rails[0]]})
            elif p.kind == "series":
                i = amps[rails[0]]
                self._add(p.id, feed, rails, "Resistor", p.part,
                          r=(at["vin"][p.id] - v[rails[0]]) / i if i > 0 else p.r)
            else:
                kind = "LDO" if p.kind == "ldo" else "Converter"
                self._add(p.id, feed, rails, kind, p.part, v={r: v[r] for r in rails})
                if p.iq > 0:
                    self._add_load(f"{p.id} Iq", feed, sign[feed] * p.iq, sign[feed] * p.iq)
            box = self.what[p.id]
            box.update(source=p, amps=amps)
        place(self.boxes)
        self._emit()

    def _add(self, pid: str, feed: str, rails: list[str], kind: str, number: str, **more) -> None:
        self.boxes.append(Box(pid, feed, list(rails), False))
        self.what[pid] = {"kind": kind, "part": number, **more}

    def _add_load(self, pid: str, feed: str, typ: float, top: float) -> None:
        self.boxes.append(Box(pid, feed, [], True))
        self.what[pid] = {"kind": "Load", "part": "", "i": (typ, top)}

    def _new(self) -> int:
        self.next_id += 1
        return self.next_id

    def _emit(self) -> None:
        port_in: dict[str, tuple] = {}
        port_out: dict[str, tuple] = {}
        for b in self.boxes:
            w = self.what[b.id]
            kind, n = w["kind"], max(1, len(b.rails))
            pid, height = self._new(), 60 * n
            x, y = 10 + _COL * b.col, 5 * round((140 + _ROW * b.row - height / 2) / 5)
            for k, rail in enumerate(b.rails):
                port_out[rail] = (x + _WIDTH[kind], y + 30 + 60 * k, pid, k + 1, k, n)
            if b.feed:
                port_in[b.id] = (x, y + height // 2 if kind != "Load" else y + 30, pid)
            self._part(b, w, kind, pid, x, y, height)
        for rail, start in port_out.items():
            ends = [port_in[b.id] for b in self.boxes if b.feed == rail]
            if ends:
                self._net(start, ends)

    def _part(self, b: Box, w: dict, kind: str, pid: int, x: int, y: int, height: int) -> None:
        out = self.parts
        out.append(f"<BPrt> {kind}, {pid}, {x}, {y}, {_clean(b.id)}")
        out += [_key("Color", _COLOR[kind]), _key("Width", _WIDTH[kind]), _key("Height", height)]
        if kind == "Resistor":
            out.append(_key("Resstnce", _num(w["r"])))
        elif w["part"]:
            out.append(_key("PartNumb", _clean(w["part"])))
        # The label style the program gives a new part: names and values shown.
        out.append(_key("VisType", 2 if kind == "Load" else 1))
        p = w.get("source")
        if b.feed:
            out.append("<Term> Input, 1")
            if kind == "Load":
                typ, top = w["i"]
                for key, amps in (("Inom", typ), ("Ipeak", top)):
                    milli = 0 < abs(amps) < 1
                    out.append(_key(key, _num(amps * (1e3 if milli else 1))))
                    if milli:
                        out.append(_key(f"{key}U", -3))
                if self.typical:
                    out.append(_key("LoadType", "False"))
            elif p is not None and kind != "Resistor":
                if p.vin_min is not None:
                    out.append(_key("VinMin", _num(p.vin_min)))
                if p.vin_max is not None:
                    out.append(_key("VinMax", _num(p.vin_max)))
        for k, rail in enumerate(b.rails, 1):
            out.append(f"<Term> Output, {k}")
            if kind == "Resistor":
                continue
            o = next((o for o in p.outputs if o.rail == rail), p.outputs[0])
            s = -1.0 if o.negative else 1.0
            out.append(_key("Vout", _num(s * w["v"][rail])))
            if kind == "Power":
                out += [_key("VoutMin", _num(s * o.v_min)), _key("VoutMax", _num(s * o.v_max))]
            if kind == "LDO":
                out.append(_key("Dropout", _num(p.dropout)))
            limit = o.i_max if kind != "Power" else p.i_max
            if limit is not None:
                out.append(_key("IoutMax", _num(limit)))
            if kind == "Converter":
                out.append(_key("NomEff", _num(self._efficiency(p, o, w))))

    def _efficiency(self, p, o, w: dict) -> float:
        """The efficiency at this current, so that LTpowerPlanner's own
        Calculate gives this solver's power."""
        i, v = w["amps"][o.rail], w["v"][o.rail]
        derate = 0.0 if self.typical else p.eff_tol
        if i <= 0:
            return efficiency(o.eff, 0.0)
        return 100.0 * v * i / (v * i + converter_loss(p, o.eff, v, i, derate))

    def _net(self, start: tuple, ends: list[tuple]) -> None:
        x0, y0, pid0, num0, k, n = start
        net = self._new()

        def wire(points, s=None, e=None) -> dict[str, Any]:
            w = {"id": self._new(), "points": points, "s": s, "e": e, "sl": [], "el": []}
            made.append(w)
            return w

        made: list[dict[str, Any]] = []
        first = (pid0, "Output", num0)
        # Outputs that run up leave in order, those that run down in reverse,
        # so the lanes of one part never cross.
        up = min(y for _, y, _ in ends) < y0
        lane = x0 + 5 * round((25 + _LANE * (k if up else n - 1 - k)) / 5)
        if len(ends) == 1:
            x1, y1, pid1 = ends[0]
            pts = [(x0, y0), (x1, y1)] if y0 == y1 else [(x0, y0), (lane, y0), (lane, y1), (x1, y1)]
            wire(pts, first, (pid1, "Input", 1))
        else:
            meet: dict[int, list] = {}
            ys = sorted({y0, *(y for _, y, _ in ends)})
            meet.setdefault(y0, []).append((wire([(x0, y0), (lane, y0)], first), "el"))
            for a, b in zip(ys, ys[1:]):
                w = wire([(lane, a), (lane, b)])
                meet.setdefault(a, []).append((w, "sl"))
                meet.setdefault(b, []).append((w, "el"))
            for x1, y1, pid1 in ends:
                meet.setdefault(y1, []).append(
                    (wire([(lane, y1), (x1, y1)], None, (pid1, "Input", 1)), "sl"))
            for group in meet.values():
                for w, end in group:
                    w[end] = [other["id"] for other, _ in group if other is not w]
        for w in made:
            out = self.wires
            out += [f"<Wire> {w['id']}, {net}", _key("ZIndex", -1)]
            for end, at in (("S", w["s"]), ("E", w["e"])):
                if at:
                    out += [_key(f"{end}TermPID", at[0]), _key(f"{end}TermTyp", at[1]),
                            _key(f"{end}TermNum", at[2])]
            for end, links in (("SWires", w["sl"]), ("EWires", w["el"])):
                if links:
                    out.append(_key(end, ", ".join(map(str, links))))
            out.append(_key("Points", "".join(f"({x},{y})" for x, y in w["points"])))


def _tab_lines(tree: Tree, mode: str, n: int, typical: bool, name: str) -> list[str]:
    tab = _Tab(tree, mode, typical)
    return [f"<Tabs> {n}, #FFFDF5E6, {_clean(name)}", "<Summ> 10, 10, 18, #FF000000, #00FFFFFF",
            *tab.parts, "<Symb> SummaryReport, 0, 10, 10, 0,0, 0,0", _key("Color", "#FF000000"),
            _key("Color2", "#00FFFFFF"), _key("Thicknss", 18), *tab.wires]


def write_ltp3(tree: Tree, path: Any) -> dict[str, Any]:
    """Two tabs per mode: typical currents and maximum currents, both at
    nominal voltages. Returns the tabs and any mode that has none."""
    lines, tabs, skipped = ["<Vers> 3.6.8"], [], []
    for mode in tree.modes:
        for typical in (True, False):
            name = f"{mode} {'typical' if typical else 'maximum'}"
            try:
                got = _tab_lines(tree, mode, len(tabs) + 1, typical, name)
            except Collapse:
                skipped.append(name)
                continue
            lines += got
            tabs.append(name)
    if not tabs:
        raise TreeError("no mode of this tree can be solved, so there is nothing to write")
    Path(path).write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    return {"file": str(path), "tabs": tabs, "skipped": skipped}
