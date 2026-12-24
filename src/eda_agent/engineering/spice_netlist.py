# SPDX-License-Identifier: Apache-2.0
"""Schematic components plus connectivity -> an LTspice deck.

The piece that was missing between the two halves this project already
had: Altium knows what is on the sheet and what connects to what, and
ltspice.py can run a deck and read the results back, but nothing turned
the first into the second. So LTspice was a calculator bolted on the
side rather than something connected to the design.

Pure by design: no Altium, no LTspice, no filesystem. It takes the
readiness payload (which the bridge's Gen_GetSpiceReadiness already
produces, including the judgement about which parts need a vendor
model) and the pin-to-net map that proj_get_connectivity_many returns,
and emits text. That keeps every interesting case testable without
either program installed.

Two things here are deliberately conservative, because a SPICE deck
that is subtly wrong still simulates:

* **Node order.** SPICE reads meaning from position: ``D1 anode
  cathode``, ``Q1 collector base emitter``. R, L and C do not care, and
  V/I only flip a sign. For anything else a wrong guess yields a clean
  run and wrong answers, so every such part is reported in
  ``pin_order_assumptions`` rather than quietly trusted.
* **Ground.** SPICE needs node 0. If the named ground net matches
  nothing on the sheet, this refuses instead of emitting: a deck with no
  ground either fails to converge or solves a different circuit, and the
  second is worse.
* **Values.** ``1M`` on a resistor is a megohm on the sheet and a
  milliohm in SPICE. R, L and C values are read the way the sheet means
  them (spice_values.py) and written so SPICE reads the same number.
* **Net names.** ``USB_D+`` and ``USB_D-`` lose their sign in a SPICE node
  name, and SPICE ignores case. Two nets never share a node name here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .spice_values import ascii_only, not_fitted, to_spice

#: Element letters whose terminals are positionally interchangeable (R, L,
#: C) or where order only sets a sign convention (V, I). Everything else
#: encodes device physics in the order and gets flagged.
_ORDER_SAFE = frozenset({"R", "L", "C", "V", "I"})

#: How many nodes each element letter takes. Anything absent is emitted
#: with whatever pins it has and flagged.
_EXPECTED_NODES = {"R": 2, "L": 2, "C": 2, "V": 2, "I": 2, "D": 2,
                   "Q": 3, "J": 3, "M": 4, "X": None}

#: Analyses LTspice understands. The caller supplies the whole directive
#: ("tran 1m"), and only the leading word is checked, so a typo becomes a
#: refusal here rather than a silent no-op run.
_ANALYSES = frozenset({"tran", "ac", "dc", "op", "noise", "tf", "four"})

#: SPICE node names: letters, digits, underscore. Everything else (a bus
#: slash, a space, a bracket) is replaced, and the rename is reported so
#: nobody has to guess which net a node refers to.
_UNSAFE_NODE = re.compile(r"[^A-Za-z0-9_]+")


@dataclass
class DeckResult:
    """A deck, and everything needed to judge whether to trust it."""

    ok: bool
    deck: str = ""
    reason: str = ""
    emitted: list[str] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    pin_order_assumptions: list[dict[str, Any]] = field(default_factory=list)
    net_renames: dict[str, str] = field(default_factory=dict)
    missing_models: list[str] = field(default_factory=list)
    model_files: list[dict[str, str]] = field(default_factory=list)
    pin_maps: dict[str, dict[str, Any]] = field(default_factory=dict)
    pin_map_problems: list[dict[str, Any]] = field(default_factory=list)
    value_readings: dict[str, dict[str, str]] = field(default_factory=dict)
    value_problems: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            **({"reason": self.reason} if self.reason else {}),
            "deck": self.deck,
            "emitted": self.emitted,
            "emitted_count": len(self.emitted),
            "skipped": self.skipped,
            "pin_order_assumptions": self.pin_order_assumptions,
            "net_renames": self.net_renames,
            "missing_models": self.missing_models,
            "model_files": self.model_files,
            "pin_maps": self.pin_maps,
            "pin_map_problems": self.pin_map_problems,
            "value_readings": self.value_readings,
            "value_problems": self.value_problems,
        }


class _Nodes:
    """Net names to SPICE node names, one to one.

    Two nets that end up with one node name are shorted together in the
    simulation, and nothing reports it. A sign at either end is spelled as
    a letter (``+5V`` P5V, ``USB_D-`` USB_DN), and a name already taken by
    another net, in any case, gets a number.
    """

    def __init__(self, nets: list[str]):
        self.renames: dict[str, str] = {}
        self._node: dict[str, str] = {}
        #: LTspice reads a node named GND as node 0, whatever the sheet means.
        self._taken = {"0", "gnd"}
        plain = {n for n in nets if n and not _UNSAFE_NODE.search(n)}
        # Nets that can keep their name are served first, so a renamed one
        # never takes it from them.
        for net in sorted(set(nets), key=lambda n: (n not in plain, n)):
            if net:
                self._assign(net)

    def _assign(self, net: str) -> None:
        name = re.sub(r"^\+", "P", re.sub(r"^-", "N", net))
        name = re.sub(r"\+$", "P", re.sub(r"-$", "N", name))
        name = _UNSAFE_NODE.sub("_", name).strip("_") if _UNSAFE_NODE.search(name) else name
        base = "N_" + name if name in ("", "0") else name
        base = "N_unnamed" if base == "N_" else base
        name, n = base, 2
        while name.lower() in self._taken:
            name, n = f"{base}_{n}", n + 1
        self._taken.add(name.lower())
        self._node[net] = name
        if name != net:
            self.renames[net] = name

    def __call__(self, net: str) -> str:
        if net not in self._node:
            self._assign(net)
        return self._node[net]


def _prefix_of(component: dict[str, Any]) -> str:
    """The element letter, preferring what the sheet already says."""
    for key in ("spice_prefix", "suggested_prefix"):
        value = str(component.get(key) or "").strip()
        if value:
            return value[0].upper()
    return ""


def _values_of(component: dict[str, Any]) -> list[str]:
    """What the sheet says the value is, the best source first."""
    found = [str(component.get(key) or "").strip()
             for key in ("value", "suggested_value", "comment")]
    # "=Value" is a reference to another parameter that was not resolved.
    return [v for v in found if v and not v.startswith("=")]


def _value_of(component: dict[str, Any]) -> str:
    return next(iter(_values_of(component)), "")


def _pins_in_order(pins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pins sorted by pin number, numerically where possible.

    A symbol numbering its pins 1, 2, 10 must not order them 1, 10, 2,
    which is what plain string sorting does and is exactly the kind of
    error that produces a deck that runs and lies.
    """
    def key(pin):
        raw = str(pin.get("pin_number", "")).strip()
        try:
            return (0, int(raw), "")
        except ValueError:
            return (1, 0, raw)
    return sorted(pins, key=key)


def validate_analysis(analysis: str) -> str | None:
    """None if usable, else why not."""
    text = str(analysis or "").strip().lstrip(".")
    if not text:
        return "no analysis given (e.g. 'tran 1m', 'ac dec 100 1 1meg', 'op')"
    head = text.split()[0].lower()
    if head not in _ANALYSES:
        return (f"unknown analysis {head!r}; expected one of "
                f"{sorted(_ANALYSES)}")
    return None


def build_deck(components: list[dict[str, Any]],
               connectivity: dict[str, list[dict[str, Any]]],
               *,
               analysis: str,
               ground_net: str = "GND",
               title: str = "eda-agent generated deck",
               extra_directives: tuple[str, ...] = (),
               missing_models: tuple[str, ...] = (),
               on_missing_model: str = "refuse",
               models: dict[str, dict[str, Any]] | None = None) -> DeckResult:
    """Emit an LTspice deck.

    ``components`` are readiness entries (designator + spice/suggested
    prefix and value); ``connectivity`` maps designator to that
    component's pins as proj_get_connectivity_many returns them
    (``pin_number``, ``net``). ``missing_models`` names parts the caller
    already knows need a vendor model, and ``on_missing_model`` decides
    whether that is fatal.

    ``models`` maps a designator to the vendor model linked to it:
    ``{"name": "LT3080", "file": "C:/.../LT3080.sub", "nodes": [...model
    node names in order...], "override": [...saved pin numbers...]}``.
    For a subcircuit (X) the nodes are then emitted in the MODEL's order,
    matched to the symbol's pins by name (see sim/pin_map.py), the model
    name replaces the Comment, and the file is listed in ``model_files``
    and included by its base name. A part whose pins cannot be matched is
    left out and reported in ``pin_map_problems`` rather than guessed.
    For D/Q/M/J the model name is used and, when the pin names say which
    terminal is which (A/K, C/B/E, D/G/S), that order replaces the
    pin-number assumption.
    """
    from ..sim import pin_map as _pin_map

    models = {str(k): v for k, v in (models or {}).items()}
    problem = validate_analysis(analysis)
    if problem:
        return DeckResult(ok=False, reason=problem)

    if on_missing_model not in ("refuse", "placeholder"):
        return DeckResult(ok=False, reason=(
            f"on_missing_model must be 'refuse' or 'placeholder', "
            f"not {on_missing_model!r}"))

    missing = sorted(set(missing_models))
    if missing and on_missing_model == "refuse":
        return DeckResult(ok=False, missing_models=missing, reason=(
            f"{len(missing)} part(s) need a manufacturer SPICE model and "
            f"none was supplied: {', '.join(missing)}. Fetch the vendor "
            f".lib/.mdl and attach it (sim_attach_model), or pass "
            f"on_missing_model='placeholder' to emit a deck that leaves "
            f"them as comments and will not run until they are filled in."))

    ground_key = ground_net.strip().upper()
    node_of = _Nodes([net for pins in connectivity.values() for pin in pins or []
                      for net in [str(pin.get("net") or "").strip()]
                      if net.upper() != ground_key])
    renames = node_of.renames
    value_readings: dict[str, dict[str, str]] = {}
    value_problems: list[dict[str, str]] = []
    lines: list[str] = []
    emitted: list[str] = []
    skipped: list[dict[str, str]] = []
    assumptions: list[dict[str, Any]] = []
    model_files: list[dict[str, str]] = []
    include_names: dict[str, str] = {}
    used_maps: dict[str, dict[str, Any]] = {}
    map_problems: list[dict[str, Any]] = []
    ground_seen = False

    def include(path: str) -> None:
        if not path or path in include_names:
            return
        import ntpath
        base = ntpath.basename(path.replace("/", "\\")) or "model.lib"
        stem, dot, ext = base.rpartition(".")
        if not dot:
            stem, ext = base, "lib"
        name, n = base, 2
        taken = set(include_names.values())
        while name.lower() in {t.lower() for t in taken}:
            name = f"{stem}_{n}.{ext}"
            n += 1
        include_names[path] = name
        model_files.append({"path": path, "include_as": name})

    for component in sorted(components, key=lambda c: str(c.get("designator", ""))):
        designator = str(component.get("designator", "")).strip()
        if not designator:
            continue
        if designator in missing:
            lines.append(f"* {designator} needs a manufacturer SPICE model; not emitted")
            skipped.append({"designator": designator, "why": "needs a vendor model"})
            continue

        if not_fitted(*_values_of(component)):
            lines.append(f"* {designator} is marked as not fitted")
            skipped.append({"designator": designator, "why": "marked as not fitted"})
            continue

        prefix = _prefix_of(component)
        if not prefix:
            skipped.append({"designator": designator,
                            "why": "no SPICE prefix on the sheet and none suggested"})
            continue

        pins = _pins_in_order(connectivity.get(designator) or [])
        if not pins:
            skipped.append({"designator": designator,
                            "why": "no connectivity returned for it"})
            continue

        model = models.get(designator) or {}
        mapping = None
        if prefix == "X" and model.get("nodes"):
            mapping = _pin_map.propose(list(model["nodes"]), pins,
                                       override=model.get("override"))
            if not mapping.get("ok"):
                map_problems.append({"designator": designator,
                                     "model": model.get("name", ""),
                                     "left_out": True,
                                     "reason": mapping.get("reason", ""),
                                     "nodes": mapping.get("nodes", [])})
                lines.append(f"* {designator} ({model.get('name', '')}) left out: its pins "
                             f"could not be matched to the model's nodes")
                skipped.append({"designator": designator,
                                "why": "its pins could not be matched to the model's "
                                       "nodes; see pin_map_problems"})
                continue
        elif prefix in _pin_map.STANDARD_ORDERS:
            mapping = _pin_map.standard_order(prefix, pins)

        if mapping is not None:
            by_number = {str(p.get("pin_number", "")).strip(): p for p in pins}
            ordered = []
            for node in mapping["nodes"]:
                if node.get("how") == "unused":
                    # A model port no pin reaches: its own floating node,
                    # which is what LTspice does for an unconnected port.
                    ordered.append({"pin_number": "", "net": f"NC_{designator}_{node['index']}"})
                    continue
                nets = {str((by_number.get(n) or {}).get("net") or "").strip()
                        for n in node["pins"]}
                nets.discard("")
                if len(nets) > 1:
                    map_problems.append({
                        "designator": designator, "node": node["node"],
                        "reason": f"pins {node['pins']} of one model node sit on "
                                  f"different nets {sorted(nets)}; the first was used"})
                first = next((by_number.get(n) for n in node["pins"]
                              if (by_number.get(n) or {}).get("net")), None)
                ordered.append(first or {"pin_number": ",".join(node["pins"]), "net": ""})
            pins_for_nodes = ordered
            used_maps[designator] = {"method": mapping["method"],
                                     "nodes": mapping["nodes"],
                                     "unused_pins": mapping.get("unused_pins", [])}
        else:
            pins_for_nodes = pins

        nodes = []
        for pin in pins_for_nodes:
            net = str(pin.get("net") or "").strip()
            if not net:
                nodes = []
                break
            if net.upper() == ground_key:
                ground_seen = True
                nodes.append("0")
            else:
                nodes.append(node_of(net))
        if not nodes:
            skipped.append({"designator": designator,
                            "why": "at least one pin is on no net"})
            continue

        expected = _EXPECTED_NODES.get(prefix, None)
        if prefix == "M" and mapping is not None and len(nodes) == 3:
            expected = 3     # LTspice's VDMOS power FETs take D G S
        if expected is not None and len(nodes) != expected:
            skipped.append({"designator": designator,
                            "why": f"{prefix} needs {expected} nodes, "
                                   f"connectivity gave {len(nodes)}"})
            continue

        value = str(model.get("name") or "").strip() or _value_of(component)
        if not value:
            skipped.append({"designator": designator, "why": "no value"})
            continue
        if prefix in "RLC" and not model.get("name"):
            tries = [(raw, *to_spice(raw, prefix)) for raw in _values_of(component)]
            read = next((t for t in tries if t[1]), None)
            if read is None:
                lines.append(f"* {designator} left out: its value could not be read")
                value_problems.append({"designator": designator, "value": value,
                                       "why": tries[0][2]})
                skipped.append({"designator": designator, "why": tries[0][2]})
                continue
            value = read[1]
            if value != read[0]:
                value_readings[designator] = {"sheet": read[0], "deck": value}
        else:
            value = ascii_only(value)
        if model.get("file"):
            include(str(model["file"]))

        name = designator if designator[0].upper() == prefix else prefix + designator
        lines.append(" ".join([name, *nodes, value]))
        emitted.append(designator)

        if mapping is not None and not mapping.get("needs_review"):
            continue
        if mapping is not None:
            assumptions.append({
                "designator": designator, "prefix": prefix, "nodes": nodes,
                "method": mapping["method"],
                "mapping": [{"node": n["node"], "pins": n["pins"], "how": n["how"]}
                            for n in mapping["nodes"]],
                "why": ("node order came from pin-number order because no model "
                        "node name matched a pin name" if mapping["method"] ==
                        "pin_number_order" else
                        "some nodes were matched through an alias (e.g. VIN=IN); "
                        "confirm the mapping"),
            })
            continue
        if prefix not in _ORDER_SAFE:
            assumptions.append({
                "designator": designator,
                "prefix": prefix,
                "nodes": nodes,
                "pin_numbers": [str(p.get("pin_number", "")) for p in pins],
                "why": (f"node order for {prefix} encodes the device's "
                        f"terminals and was taken from pin number order; "
                        f"check it against the symbol"),
            })

    if not emitted:
        return DeckResult(ok=False, skipped=skipped, missing_models=missing,
                          net_renames=renames, reason=(
                              "nothing could be emitted; see skipped for why "
                              "each component was left out"))

    left_out = [p["designator"] for p in map_problems if p.get("left_out")]
    if left_out and on_missing_model == "refuse":
        # A deck without the part that has the model runs and answers for
        # a different circuit (the live check read 0 V at the output), so
        # this is a refusal, exactly like a missing model.
        return DeckResult(ok=False, skipped=skipped, missing_models=missing,
                          net_renames=renames, pin_map_problems=map_problems,
                          reason=(f"{', '.join(left_out)}: pins could not be matched "
                                  f"to the model's nodes, so the deck would simulate "
                                  f"a different circuit. Save the map with "
                                  f"sim_set_pin_map, or pass on_missing_model="
                                  f"'placeholder' to get the rest as a starting point."))

    if value_problems and on_missing_model == "refuse":
        listed = "; ".join(f"{p['designator']}: {p['why']}" for p in value_problems)
        return DeckResult(ok=False, skipped=skipped, missing_models=missing,
                          net_renames=renames, value_problems=value_problems,
                          reason=(f"values that could not be read: {listed}. Correct them on "
                                  f"the sheet, or pass on_missing_model='placeholder' to "
                                  f"leave those parts out as comments."))

    if not ground_seen:
        return DeckResult(ok=False, skipped=skipped, missing_models=missing,
                          net_renames=renames, reason=(
                              f"no pin sits on the ground net {ground_net!r}, so the "
                              f"deck would have no node 0. SPICE needs one: without "
                              f"it the deck either fails to converge or solves a "
                              f"different circuit. Pass ground_net to name the net "
                              f"this schematic actually uses."))

    includes = [f'.include "{m["include_as"]}"' for m in model_files]
    body = [f"* {title}", *lines, *includes, *extra_directives,
            "." + str(analysis).strip().lstrip("."), ".end", ""]
    return DeckResult(ok=True, deck="\n".join(body), emitted=emitted,
                      skipped=skipped, pin_order_assumptions=assumptions,
                      net_renames=renames, missing_models=missing,
                      model_files=model_files, pin_maps=used_maps,
                      pin_map_problems=map_problems, value_readings=value_readings,
                      value_problems=value_problems)
