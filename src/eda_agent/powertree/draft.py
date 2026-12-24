# SPDX-License-Identifier: Apache-2.0
"""A first power tree from a compiled netlist.

Regulators are recognised by their pin names (an input and an output or
switch pin), a switcher's rail is followed through its inductor, and the
chips with a supply pin on a rail become its loads. What a schematic does
not say, the currents above all, is left empty and listed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from ..core.net_naming import is_ground_net, is_power_net
from ..design.value_parser import try_parse_value
from ..sim.deck import rail_voltage

_IN = re.compile(r"^(?:[PADS]?V_?IN|VI|IN|PVCC_?IN|VS|VSUP|VSUPPLY)[_\-]?[A-D\d]*$", re.I)
_OUT = re.compile(r"^(?:V_?OUT|OUT|VO|LDO_?OUT|VOUT_?SNS|VOS)[_\-]?[A-D\d]*$", re.I)
_SWITCH = re.compile(r"^(?:SW|LX|PH|PHASE|SWITCH|VSW)[_\-]?[A-D\d]*$", re.I)
_SUPPLY = re.compile(r"^(?:[ADPS]?V_?(?:CC|DD|IN|BAT|BUS|S|M|P|IO|SYS|SUP|LOGIC|REG)"
                     r"[_\-/A-Z\d.]*|V\+|VP|VPOS|VREF_?IN|\+?\d+V\d*)$", re.I)
_NOT_LOADS = re.compile(r"^(?:R|C|L|FB|F|D|LED|TP|J|JP|P|CN|CON|X|Y|BT|BAT|Q|T|TR|SW|S|K|RN|"
                        r"MH|H|FID|MP|NT|RV|TVS|Z)\d", re.I)
_SOURCE_PART = re.compile(r"^(?:J|P|CN|CON|X|BT|BAT|USB)\d", re.I)
_SERIES = {"FB": 10.0, "F": 10.0, "L": 10.0, "R": 1.0}     # prefix -> highest value taken
_SWITCH_PART = re.compile(r"load.?switch|power.?switch|e-?fuse|ideal.?diode|hot.?swap", re.I)
_CONVERTER = re.compile(r"buck|boost|step.?(?:down|up)|dc.?dc|switching|converter|smps", re.I)


def _prefix(ref: str) -> str:
    return re.match(r"^[A-Za-z]*", ref).group(0).upper()


class _Netlist:
    def __init__(self, pins: list[dict[str, Any]], parts: list[dict[str, Any]]):
        self.of_part: dict[str, list[tuple[str, str]]] = defaultdict(list)
        self.on_net: dict[str, set[str]] = defaultdict(set)
        for row in pins:
            net, ref = str(row.get("net") or ""), str(row.get("component") or "")
            if not net or net == "?" or not ref:
                continue
            self.of_part[ref].append((str(row.get("pin_name") or ""), net))
            self.on_net[net].add(ref)
        self.info = {str(p.get("designator") or ""): p for p in parts}

    def text(self, ref: str) -> str:
        p = self.info.get(ref, {})
        return " ".join(str(p.get(k) or "") for k in ("comment", "lib_ref", "description"))

    def other_end(self, ref: str, net: str) -> str:
        """The far net of a two-terminal part."""
        nets = {n for _, n in self.of_part[ref]}
        return next(iter(nets - {net})) if len(nets) == 2 and net in nets else ""


def _through(nl: _Netlist, net: str, prefix: str) -> list[str]:
    ends = [nl.other_end(ref, net) for ref in sorted(nl.on_net[net]) if _prefix(ref) == prefix]
    return [e for e in ends if e and not is_ground_net(e)]


def _regulator(nl: _Netlist, ref: str) -> dict[str, Any] | None:
    pins = nl.of_part[ref]
    if not any(is_ground_net(net) for _, net in pins):
        return None
    ins = [n for name, n in pins if _IN.match(name) and not is_ground_net(n)]
    switch = list(dict.fromkeys(n for name, n in pins if _SWITCH.match(name)
                                and not is_ground_net(n)))
    outs = [n for name, n in pins if _OUT.match(name) and not is_ground_net(n)]
    topology = ""
    made: list[str] = []
    for net in switch:
        for end in _through(nl, net, "L"):
            if end in switch:
                topology = "buck-boost"
            elif end in ins or (not ins and is_power_net(end) and outs):
                topology = "boost"
                ins = ins or [end]
                made += [d for d in _through(nl, net, "D") if d not in ins]
            else:
                topology = topology or "buck"
                made.append(end)
    if topology != "buck":
        made += [n for n in outs if n not in switch]
    made = [n for n in dict.fromkeys(made) if n not in ins]
    feed = next(iter(sorted(ins, key=lambda n: not is_power_net(n))), "")
    if not feed or not made or not any(is_power_net(n) for n in (feed, *made)):
        return None
    what = nl.text(ref)
    kind = "converter" if switch or _CONVERTER.search(what) else (
        "series" if _SWITCH_PART.search(what) else "ldo")
    return {"id": ref, "kind": kind, "from": feed, "made": made, "topology": topology}


def draft_tree(pins: list[dict[str, Any]], parts: list[dict[str, Any]],
               name: str = "Power tree") -> dict[str, Any]:
    """``{"tree", "to_fill", "notes"}`` from Altium's pin list and parts."""
    nl = _Netlist(pins, parts)
    refs = sorted(nl.of_part, key=lambda r: (_prefix(r), int(re.sub(r"\D", "", r) or 0), r))
    regs = [r for ref in refs if not _NOT_LOADS.match(ref) and (r := _regulator(nl, ref))]
    notes: list[str] = []
    maker: dict[str, str] = {}
    for r in regs:
        keep = []
        for net in r["made"]:
            if net in maker:
                notes.append(f"{net} is made by both {maker[net]} and {r['id']}; it is drawn "
                             f"under {maker[net]}")
            else:
                maker[net] = r["id"]
                keep.append(net)
        r["made"] = keep
    regs = [r for r in regs if r["made"]]
    is_reg = {r["id"] for r in regs}

    loads: dict[str, list[str]] = defaultdict(list)
    for ref in refs:
        if ref in is_reg or _NOT_LOADS.match(ref):
            continue
        for net in dict.fromkeys(n for pin, n in nl.of_part[ref]
                                 if _SUPPLY.match(pin) and not is_ground_net(n)):
            loads[net].append(ref)

    # Fuses, beads and links between two supply nets, in no direction yet.
    supply = {n for n in nl.on_net if is_power_net(n)} | set(maker) | {r["from"] for r in regs}
    supply = (supply | set(loads)) - {n for pins_of in nl.of_part.values()
                                      for pin, n in pins_of if _SWITCH.match(pin)}
    links: list[tuple[str, str, str]] = []
    for ref in refs:
        limit = _SERIES.get(_prefix(ref))
        nets = sorted({n for _, n in nl.of_part[ref]})
        if limit is None or len(nets) != 2 or any(is_ground_net(n) for n in nets):
            continue
        ohms = try_parse_value(str(nl.info.get(ref, {}).get("comment") or "").split(" ")[0])
        if _prefix(ref) == "R" and (ohms is None or ohms > limit):
            continue
        if all(n in supply for n in nets):
            links.append((ref, *nets))

    # Links point away from what is already supplied.
    series: list[dict[str, Any]] = []
    fed = set(maker)
    left = list(links)

    def spread() -> None:
        moved = True
        while moved:
            moved = False
            for link in list(left):
                ref, a, b = link
                if (a in fed) == (b in fed):
                    continue
                if b in fed:
                    a, b = b, a
                left.remove(link)
                fed.add(b)
                series.append({"id": ref, "kind": "series", "from": a, "rail": b})
                moved = True

    spread()
    wanted = {r["from"] for r in regs} | {n for n in loads if is_power_net(n)}
    ends = {n for link in left for n in link[1:]}
    sources: list[str] = []
    order = sorted((wanted | ends) - fed, key=lambda n: (
        not any(_SOURCE_PART.match(r) for r in nl.on_net[n]), n not in wanted, n))
    for net in order:
        if net in fed or (net not in wanted and not any(_SOURCE_PART.match(r)
                                                        for r in nl.on_net[net])):
            continue
        sources.append(net)
        fed.add(net)
        spread()
    for ref, a, b in left:
        if a in fed and b in fed:
            notes.append(f"{ref} joins {a} and {b}, which are both supplied already; left out")

    out: list[dict[str, Any]] = []
    fill: list[str] = []
    rail_names = [*sources, *maker, *(s["rail"] for s in series)]
    taken = set(is_reg) | {s["id"] for s in series}

    def said(net: str, what: str) -> float | None:
        v = rail_voltage(net)
        if v is None:
            fill.append(f"{what}: the voltage of {net}")
        return v

    for net in sources:
        by = sorted(r for r in nl.on_net[net] if _SOURCE_PART.match(r))
        row = {"id": by[0] if by and by[0] not in taken else f"Source {net}", "kind": "source",
               "rail": net}
        taken.add(row["id"])
        out.append({**row, "v": said(net, row["id"])})
        if not by:
            notes.append(f"{net}: no part on the schematic makes it, so it is drawn as a source")
    for r in regs:
        row = {"id": r["id"], "kind": r["kind"], "from": r["from"]}
        comment = str(nl.info.get(r["id"], {}).get("comment") or "")
        if comment:
            row["part"] = comment
        if r["kind"] == "series":
            row["rail"] = r["made"][0]
            out.append(row)
            continue
        if r["topology"]:
            row["topology"] = r["topology"]
        if r["kind"] == "ldo" and len(r["made"]) > 1:
            for net in r["made"]:
                out.append({**row, "id": f"{r['id']}.{net}", "rail": net,
                            "v_out": said(net, r["id"])})
        elif len(r["made"]) == 1:
            out.append({**row, "rail": r["made"][0], "v_out": said(r["made"][0], r["id"])})
        else:
            out.append({**row, "outputs": [{"rail": n, "v_out": said(n, r["id"])}
                                           for n in r["made"]]})
        fill.append(f"{r['id']}: its current limit" + (
            " and efficiency" if r["kind"] == "converter" else " and dropout")
            + ", from the datasheet")
    out += series
    for net in rail_names:
        for ref in loads.get(net, []):
            row = {"id": ref if len([n for n in loads if ref in loads[n]]) == 1
                   else f"{ref} {net}", "kind": "load", "from": net, "i": None, "i_max": None}
            comment = str(nl.info.get(ref, {}).get("comment") or "")
            if comment:
                row["part"] = comment
            out.append(row)
            fill.append(f"{row['id']}: its typical and maximum current in each mode")
    away = sorted({r for net in rail_names if net not in sources for r in nl.on_net[net]
                   if _SOURCE_PART.match(r)})
    if away:
        notes.append("rails also reach these connectors; add a load for what is plugged in: "
                     + ", ".join(away))
    return {"tree": {"name": name, "modes": ["normal"], "parts": out},
            "to_fill": fill, "notes": notes}
