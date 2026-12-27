# SPDX-License-Identifier: Apache-2.0
"""The power tree as a person writes it, read into checked records.

Rails join the parts: a source or regulator names the rail it makes, and
everything fed by it says ``from: <rail>``. Voltages and currents are
magnitudes inside; a negative rail keeps its sign for display only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

KINDS = ("source", "converter", "ldo", "series", "load")
TOPOLOGIES = ("", "buck", "boost", "buck-boost", "flyback", "inverting", "charge-pump")
#: Assumed when a converter gives no efficiency (LTpowerPlanner's default too).
DEFAULT_EFF = 90.0

_PREFIX = {"": 1.0, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6}
_NUMBER = re.compile(r"^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([pnumkM]?)"
                     r"(?:V|A|W|Ah|Wh|[Oo]hms?|R|C|K/W|C/W|%)?$")


class TreeError(ValueError):
    """The tree cannot be read; the message lists every problem found."""


def number(value: Any, what: str) -> float:
    """``0.15``, ``"150m"``, ``"150 mA"`` or ``"20uA"`` as a float."""
    if isinstance(value, bool) or value is None:
        raise TreeError(f"{what}: {value!r} is not a number")
    if isinstance(value, (int, float)):
        out = float(value)
    else:
        text = str(value).strip().replace("\u00b5", "u").replace("\u03bc", "u").replace("\u03a9", "R")
        m = _NUMBER.match(text)
        if not m:
            raise TreeError(f"{what}: cannot read {value!r} as a number (write 0.15 or \"150m\")")
        out = float(m.group(1)) * _PREFIX[m.group(2)]
    if out != out or out in (float("inf"), float("-inf")):
        raise TreeError(f"{what}: {value!r} is not a finite number")
    return out


@dataclass
class Output:
    """One regulated output of a converter or LDO, or a source's rail."""
    rail: str
    v: float
    v_min: float
    v_max: float
    negative: bool = False
    i_max: Optional[float] = None
    eff: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class Part:
    id: str
    kind: str
    name: str = ""
    part: str = ""
    feeds: dict[str, str] = field(default_factory=dict)   # mode -> rail it draws from
    outputs: list[Output] = field(default_factory=list)
    off_in: frozenset = frozenset()
    # regulators
    topology: str = ""
    iq: float = 0.0
    i_off: float = 0.0
    eff_tol: float = 0.0
    vin_min: Optional[float] = None
    vin_max: Optional[float] = None
    dropout: float = 0.0
    theta_ja: Optional[float] = None
    tj_max: float = 125.0
    # series parts and the source's own resistance
    r: float = 0.0
    drop: float = 0.0
    i_max: Optional[float] = None
    p_max: Optional[float] = None
    capacity_ah: Optional[float] = None
    # loads: per mode, None where nothing is known
    i: dict[str, Optional[float]] = field(default_factory=dict)
    i_peak: dict[str, Optional[float]] = field(default_factory=dict)
    constant_power: bool = False
    v_need_min: Optional[float] = None
    v_need_max: Optional[float] = None

    @property
    def rails(self) -> list[str]:
        return [o.rail for o in self.outputs]


@dataclass
class Tree:
    name: str
    modes: list[str]
    shares: dict[str, float]
    parts: list[Part]
    ambient_c: float = 25.0
    margin_pct: float = 20.0
    notes: list[str] = field(default_factory=list)

    def maker(self) -> dict[str, tuple[Part, Output]]:
        return {o.rail: (p, o) for p in self.parts for o in p.outputs}

    def ordered(self) -> list[Part]:
        """Parts with every feeder before what it feeds, over all modes."""
        makes = self.maker()
        state: dict[str, int] = {}
        out: list[Part] = []

        def visit(p: Part, path: tuple) -> None:
            if state.get(p.id) == 2:
                return
            if state.get(p.id) == 1:
                raise TreeError("the tree loops: " + " -> ".join((*path, p.id)))
            state[p.id] = 1
            for rail in dict.fromkeys(p.feeds.values()):
                visit(makes[rail][0], (*path, p.id))
            state[p.id] = 2
            out.append(p)

        for p in self.parts:
            visit(p, ())
        return out


# ------------------------------------------------------------------ reading
_COMMON = {"id", "kind", "name", "part", "from", "off_in", "note"}
_REG = _COMMON | {"rail", "v_out", "tol_pct", "v_out_min", "v_out_max", "i_max", "outputs",
                  "iq", "i_off", "v_in_min", "v_in_max", "theta_ja", "tj_max"}
_KEYS = {
    "source": {"id", "kind", "name", "part", "note", "rail", "v", "v_min", "v_max", "i_max",
               "r", "capacity_ah", "off_in"},
    "converter": _REG | {"eff", "eff_tol", "topology"},
    "ldo": _REG | {"dropout"},
    "series": _COMMON | {"rail", "r", "drop", "i_max", "p_max"},
    "load": _COMMON | {"i", "i_max", "p", "p_max", "v_min", "v_max"},
}
_OUT_KEYS = {"rail", "v_out", "tol_pct", "v_out_min", "v_out_max", "i_max", "eff"}


def _mode_name(key: Any) -> str:
    """YAML reads a mode written ``off`` or ``on`` as a truth value."""
    return {True: "on", False: "off"}[key] if isinstance(key, bool) else str(key)


class _Reader:
    def __init__(self, modes: list[str]):
        self.modes, self.bad, self.notes = modes, [], []

    def num(self, d: dict, key: str, what: str, default: Any = None,
            low: Optional[float] = 0.0) -> Any:
        if d.get(key) is None:
            return default
        try:
            v = number(d[key], f"{what}.{key}")
        except TreeError as exc:
            self.bad.append(str(exc))
            return default
        if low is not None and v < low:
            self.bad.append(f"{what}.{key}: {v:g} is below {low:g}")
            return default
        return v

    def per_mode(self, value: Any, what: str, conv) -> dict[str, Any]:
        """A value for every mode: one for all, or a map with ``default``."""
        if not isinstance(value, dict):
            return {m: conv(value, what) for m in self.modes}
        value = {_mode_name(k): v for k, v in value.items()}
        unknown = set(value) - set(self.modes) - {"default"}
        if unknown:
            self.bad.append(f"{what}: no such mode: {', '.join(sorted(map(str, unknown)))}")
        return {m: conv(value.get(m, value.get("default")), f"{what}.{m}") for m in self.modes}

    def amount(self, value: Any, what: str) -> Optional[float]:
        if value is None:
            return None
        try:
            return abs(number(value, what))
        except TreeError as exc:
            self.bad.append(str(exc))
            return None

    def efficiency(self, value: Any, what: str) -> list[tuple[float, float]]:
        if value is None:
            return []
        rows = value if isinstance(value, (list, tuple)) else [[0.0, value]]
        out = []
        for row in rows:
            try:
                i, e = row
                out.append((abs(number(i, what)), number(e, what)))
            except (TreeError, TypeError, ValueError):
                self.bad.append(f"{what}: write one percentage, or points [[amps, percent], ...]")
                return []
        out.sort()
        if any(not 1.0 < e <= 100.0 for _, e in out):
            self.bad.append(f"{what}: efficiency is a percentage, above 1 and up to 100")
        if len({i for i, _ in out}) != len(out):
            self.bad.append(f"{what}: two points at the same current")
        return out

    def output(self, d: dict, what: str, rail: str, eff: Any) -> Optional[Output]:
        v = self.num(d, "v_out", what, low=None)
        if v is None:
            if d.get("v_out") is None:
                self.bad.append(f"{what}: v_out is missing")
            return None
        if v == 0:
            self.bad.append(f"{what}: v_out is 0")
            return None
        tol = self.num(d, "tol_pct", what, 0.0)
        a = self.num(d, "v_out_min", what, abs(v) * (1 - tol / 100), low=None)
        b = self.num(d, "v_out_max", what, abs(v) * (1 + tol / 100), low=None)
        lo, hi = sorted((abs(a), abs(b)))
        if not lo <= abs(v) * (1 + 1e-12) or not abs(v) <= hi * (1 + 1e-12):
            self.bad.append(f"{what}: v_out {v:g} is outside its own min and max")
        i_max = d.get("i_max")
        return Output(str(d.get("rail") or rail), abs(v), lo, hi, v < 0,
                      self.amount(i_max, f"{what}.i_max"),
                      self.efficiency(d.get("eff", eff), f"{what}.eff"))


def _part(r: _Reader, d: Any, n: int) -> Optional[Part]:
    if not isinstance(d, dict):
        r.bad.append(f"parts[{n}] is not a mapping")
        return None
    pid, kind = str(d.get("id") or "").strip(), str(d.get("kind") or "").strip().lower()
    what = pid or f"parts[{n}]"
    if not pid:
        r.bad.append(f"{what}: id is missing")
    if kind not in KINDS:
        r.bad.append(f"{what}: kind is one of {', '.join(KINDS)}, not {d.get('kind')!r}")
        return None
    extra = set(d) - _KEYS[kind]
    if extra:
        r.bad.append(f"{what}: a {kind} has no {', '.join(sorted(map(str, extra)))}")
    p = Part(pid, kind, str(d.get("name") or ""), str(d.get("part") or ""))
    off = [] if d.get("off_in") is None else d["off_in"]
    p.off_in = frozenset(map(_mode_name, off if isinstance(off, (list, tuple)) else [off]))
    if p.off_in - set(r.modes):
        r.bad.append(f"{what}.off_in: no such mode: {', '.join(sorted(p.off_in - set(r.modes)))}")
    if kind != "source":
        if not d.get("from"):
            r.bad.append(f"{what}: from (the rail that feeds it) is missing")
        else:
            feeds = r.per_mode(d["from"], f"{what}.from", lambda v, w: str(v) if v else "")
            p.feeds = {m: rail for m, rail in feeds.items() if rail}
            for m in r.modes:
                if m not in p.feeds and m not in p.off_in:
                    r.bad.append(f"{what}.from: names no rail for mode {m}")
    if kind == "source":
        v = r.num(d, "v", what, low=None)
        ends = [r.num(d, k, what, low=None) for k in ("v_min", "v_max")]
        if v is None and None not in ends:
            v = sum(ends) / 2
            r.notes.append(f"{pid}: no nominal voltage; the middle of its range, {v:g} V, is used")
        if not v:
            r.bad.append(f"{what}: v (the nominal voltage) is missing")
            return None
        lo, hi = sorted(abs(e if e is not None else v) for e in ends)
        if not lo <= abs(v) <= hi:
            r.bad.append(f"{what}: v {v:g} is outside v_min to v_max")
        p.outputs = [Output(str(d.get("rail") or pid), abs(v), lo, hi, v < 0)]
        p.r = r.num(d, "r", what, 0.0)
        p.capacity_ah = r.num(d, "capacity_ah", what)
        p.i_max = r.amount(d.get("i_max"), f"{what}.i_max")
    elif kind in ("converter", "ldo"):
        rows = d.get("outputs")
        if rows is not None and any(d.get(k) is not None for k in _OUT_KEYS - {"eff"}):
            r.bad.append(f"{what}: give outputs, or v_out and rail, not both")
        if rows is None:
            rows = [d]
        elif not isinstance(rows, list) or not rows:
            r.bad.append(f"{what}.outputs is a list of outputs")
            rows = []
        for k, row in enumerate(rows, 1):
            w = f"{what}.outputs[{k}]" if row is not d else what
            if not isinstance(row, dict):
                r.bad.append(f"{w} is not a mapping")
                continue
            if row is not d and set(row) - _OUT_KEYS:
                r.bad.append(f"{w}: an output has no {', '.join(sorted(set(row) - _OUT_KEYS))}")
            o = r.output(row, w, pid if len(rows) == 1 else f"{pid}.{k}", d.get("eff"))
            if o:
                p.outputs.append(o)
                if kind == "converter" and not o.eff:
                    o.eff = [(0.0, DEFAULT_EFF)]
                    r.notes.append(f"{o.rail}: no efficiency given, {DEFAULT_EFF:g} % assumed")
        if kind == "ldo" and len(p.outputs) > 1:
            r.bad.append(f"{what}: an ldo has one output; write one ldo per output")
        p.topology = str(d.get("topology") or "").lower()
        if p.topology not in TOPOLOGIES:
            r.bad.append(f"{what}.topology is one of {', '.join(TOPOLOGIES[1:])}")
        for attr, key in (("iq", "iq"), ("i_off", "i_off"), ("eff_tol", "eff_tol"),
                          ("dropout", "dropout")):
            setattr(p, attr, r.num(d, key, what, 0.0))
        p.vin_min, p.vin_max = (r.num(d, k, what) for k in ("v_in_min", "v_in_max"))
        p.theta_ja, p.tj_max = r.num(d, "theta_ja", what), r.num(d, "tj_max", what, 125.0)
    elif kind == "series":
        p.r, p.drop = r.num(d, "r", what, 0.0), r.num(d, "drop", what, 0.0)
        p.i_max, p.p_max = r.num(d, "i_max", what), r.num(d, "p_max", what)
        p.outputs = [Output(str(d.get("rail") or pid), 0.0, 0.0, 0.0)]
    else:
        by_power = d.get("p") is not None or d.get("p_max") is not None
        if by_power and (d.get("i") is not None or d.get("i_max") is not None):
            r.bad.append(f"{what}: give a current (i, i_max) or a power (p, p_max), not both")
        typ, top = ("p", "p_max") if by_power else ("i", "i_max")
        p.constant_power = by_power
        p.i = r.per_mode(d.get(typ), f"{what}.{typ}", r.amount)
        p.i_peak = r.per_mode(d.get(top), f"{what}.{top}", r.amount)
        for m in r.modes:
            a, b = p.i[m], p.i_peak[m]
            if a is not None and b is not None and b < a:
                r.bad.append(f"{what}: {top} {b:g} is below {typ} {a:g} in mode {m}")
        need = [r.num(d, k, what, low=None) for k in ("v_min", "v_max")]
        if need[0] is not None and need[1] is not None:
            need = sorted(map(abs, need))
        p.v_need_min, p.v_need_max = (None if v is None else abs(v) for v in need)
    return p


def parse_tree(d: Any) -> Tree:
    """The tree from its mapping. Raises TreeError naming every problem."""
    if not isinstance(d, dict):
        raise TreeError("a power tree is a mapping with modes and parts")
    raw = d.get("modes") or ["normal"]
    if isinstance(raw, str):
        raw = [raw]
    modes = [_mode_name(m) for m in raw]
    r = _Reader(modes)
    extra = set(d) - {"name", "modes", "parts", "ambient_c", "margin_pct", "note"}
    if extra:
        r.bad.append(f"a tree has no {', '.join(sorted(map(str, extra)))}")
    if len(set(modes)) != len(modes) or "default" in modes:
        r.bad.append("mode names must differ, and none may be \"default\"")
    shares: dict[str, float] = {}
    if isinstance(raw, dict):
        for m, v in raw.items():
            share = v.get("share") if isinstance(v, dict) else v
            if isinstance(v, dict) and set(v) - {"share"}:
                r.bad.append(f"modes.{m}: a mode has only share (its part of the time)")
            if share is not None:
                got = r.num({"share": share}, "share", f"modes.{m}")
                if got is not None:
                    shares[_mode_name(m)] = got
    if shares and abs(sum(shares.values()) - 1.0) > 1e-6:
        r.bad.append(f"the modes' shares of time add up to {sum(shares.values()):g}, not 1")
    rows = d.get("parts")
    if not isinstance(rows, list) or not rows:
        raise TreeError("; ".join([*r.bad, "parts is a list with at least a source"]))
    parts = [p for n, row in enumerate(rows, 1) if (p := _part(r, row, n))]
    ids = [p.id for p in parts]
    rails = [rail for p in parts for rail in p.rails]
    for what, names in (("id", ids), ("rail", rails)):
        for twice in sorted({x for x in names if names.count(x) > 1}):
            r.bad.append(f"two parts have the {what} {twice}" + (
                "; a rail fed by one of several sources is written per mode, "
                "from: {usb: VBUS, default: VBAT}" if what == "rail" else ""))
    for p in parts:
        for rail in dict.fromkeys(p.feeds.values()):
            if rail not in rails:
                r.bad.append(f"{p.id}: nothing makes the rail {rail}")
    tree = Tree(str(d.get("name") or "Power tree"), modes, shares, parts,
                r.num(d, "ambient_c", "tree", 25.0, low=None),
                r.num(d, "margin_pct", "tree", 20.0), r.notes)
    if not any(p.kind == "source" for p in parts):
        r.bad.append("there is no source")
    if r.bad:
        raise TreeError("; ".join(r.bad))
    makes = tree.maker()
    for p in tree.ordered():
        for rail in dict.fromkeys(p.feeds.values()):
            fed_negative = makes[rail][1].negative
            if p.kind == "series":
                p.outputs[0].negative = fed_negative
            elif p.kind == "ldo" and p.outputs[0].negative != fed_negative:
                raise TreeError(f"{p.id}: an ldo cannot make a rail of the other sign from {rail}")
    return tree


def read_mapping(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    import yaml
    return yaml.safe_load(text)


def load_tree(source: Any) -> Tree:
    """A tree from a mapping, or from a .yaml, .json or .ltp3 file."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.suffix.lower() in (".ltp3", ".ltp3t"):
            from .ltp3 import read_ltp3
            return parse_tree(read_ltp3(path)["tree"])
        try:
            source = read_mapping(path)
        except OSError as exc:
            raise TreeError(f"cannot read {path}: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - yaml and json errors alike
            raise TreeError(f"{path.name} is not valid: {exc}") from exc
    return parse_tree(source)
