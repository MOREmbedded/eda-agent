# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 George Saliba <george.saliba@salitronic.com>
"""The same calculator call must work on every backend.

These seven calculators are registered everywhere and are pure maths,
so "available on this backend" was already true of all of them. It was
also useless: the Altium build spelled several arguments with their
unit and the shared build spelled them tersely, so a client written
against one backend got a missing-argument error on the other. The tool
was listed, documented, and identical in behaviour, and the call still
failed. That is the least useful kind of parity there is.

Both spellings are now accepted on both sides. The fix is additive on
purpose: these are published signatures, so renaming either spelling
would break whichever callers already use it, and there is no way to
find out which those are.

The pairs are declared once and driven through the registered tools on
every backend, so a new backend or a re-registered calculator is
covered without editing this file.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from eda_agent.tools import register_backend
from eda_agent.tools.registry import ToolRegistry

_BACKENDS = ("altium", "easyeda", "kicad")

#: tool -> (call that must work, the aliased keywords to swap in)
#: Both forms must produce the SAME answer, which is the property that
#: makes them aliases rather than two similar arguments.
_CASES = {
    "pcb_calc_trace_width_for_current": (
        {"current_amps": 2.0, "copper_oz": 1.0, "delta_t_c": 10.0},
        {"current_amps": "current_a"},
    ),
    "pcb_calc_thermal_vias": (
        {"drill_mm": 0.3, "plating_um": 25.0, "board_thickness_mm": 1.6,
         "power_w": 2.0, "delta_t_c": 20.0},
        {"board_thickness_mm": "length_mm"},
    ),
    "pcb_calc_termination": (
        {"length_mils": 4000.0, "rise_time_ns": 0.5, "z0_ohms": 50.0,
         "dielectric_constant": 4.2},
        {"z0_ohms": "z0", "dielectric_constant": "er"},
    ),
}


@pytest.fixture(scope="module")
def registries():
    out = {}
    for backend in _BACKENDS:
        reg = ToolRegistry()
        register_backend(reg, backend, "full")
        # Each backend advertises the family and keeps its individual members.
        assert "pcb_calc" in reg.names, f"{backend} is missing pcb_calc"
        missing = _CASES.keys() - reg.hidden.keys()
        assert not missing, f"{backend} is missing calculators: {sorted(missing)}"
        out[backend] = reg
    return out


def _call(registry, name, kwargs):
    return asyncio.run(registry.call_tool("pcb_calc", {
        "kind": name.removeprefix("pcb_calc_"), "args": kwargs,
    }))


def _comparable(reply):
    """Keep numerical results, including nested termination calculations."""
    numbers = {}
    for key, value in reply.items():
        if key.startswith("_"):  # Dispatcher hints can vary between calls.
            continue
        if isinstance(value, dict):
            nested = _comparable(value)
            if nested:
                numbers[key] = nested
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            numbers[key] = value
    return numbers


@pytest.mark.parametrize("backend", _BACKENDS)
@pytest.mark.parametrize("name", sorted(_CASES))
def test_both_spellings_are_accepted(backend, name, registries):
    registry = registries[backend]

    canonical, aliases = _CASES[name]
    swapped = {aliases.get(k, k): v for k, v in canonical.items()}

    first = _call(registry, name, canonical)
    second = _call(registry, name, swapped)

    assert first.get("ok") is True, (
        f"{name} refused its own documented spelling on {backend}: "
        f"{first.get('reason')}")
    assert second.get("ok") is True, (
        f"{name} refused {sorted(aliases.values())} on {backend}, so a "
        f"client written for another backend cannot call it: "
        f"{second.get('reason')}")
    assert _comparable(first), f"{name} on {backend} returned no numbers"
    assert _comparable(first) == _comparable(second), (
        f"{name} on {backend} returns different numbers for the same "
        f"quantity depending on which spelling was used, so these are "
        f"not aliases")


@pytest.mark.parametrize("backend", _BACKENDS)
@pytest.mark.parametrize("name", sorted(_CASES))
def test_omitting_the_quantity_entirely_is_a_clean_refusal(
        backend, name, registries):
    """Making a required argument optional moves the error from schema
    validation to runtime, so the runtime message has to be as good.

    It must also NAME BOTH spellings: a caller who used the alias and
    misspelled it needs to know the alias exists, and a message naming
    only the canonical form sends them to the wrong fix.
    """
    registry = registries[backend]

    canonical, aliases = _CASES[name]
    aliased_key = sorted(aliases)[0]
    without = {k: v for k, v in canonical.items() if k != aliased_key}

    reply = _call(registry, name, without)

    # Two behaviours are correct and one is not. A tool with no default
    # for the quantity must refuse, and its message must name BOTH
    # spellings: a caller who used the alias and mistyped it needs to
    # know the alias exists, and a message naming only the canonical
    # form sends them to the wrong fix. A tool that DOES define a
    # default may proceed, but then it has to actually use that
    # default, which is checked by supplying it explicitly and
    # demanding the same numbers.
    #
    # Altium's termination calculator falls in the second group on
    # purpose: 50 ohms and a dielectric of 4.2 are a deliberate
    # convenience. Its defaults live in _TERMINATION_DEFAULTS rather
    # than the signature, so an absent argument is distinguishable from
    # one that happens to equal the default, which is what makes the
    # conflict check below possible at all.
    if reply.get("ok") is False:
        reason = reply.get("reason") or ""
        assert aliased_key in reason and aliases[aliased_key] in reason, (
            f"the refusal names only one spelling, so a caller who used "
            f"the other is pointed at the wrong fix: {reason!r}")
        return

    explicit = _call(registry, name, canonical)
    assert reply.get("ok") is True and explicit.get("ok") is True
    assert _comparable(explicit), f"{name} on {backend} returned no numbers"
    assert _comparable(reply) == _comparable(explicit), (
        f"{name} on {backend} accepted a call with neither {aliased_key} "
        f"nor {aliases[aliased_key]} and did NOT fall back to the "
        f"documented default, so it computed with a missing input")


@pytest.mark.parametrize("backend", _BACKENDS)
@pytest.mark.parametrize("name", sorted(_CASES))
def test_two_spellings_that_disagree_are_refused(backend, name, registries):
    """Silently preferring one would compute with a number the caller
    did not intend, and report success."""
    registry = registries[backend]

    canonical, aliases = _CASES[name]
    key = sorted(aliases)[0]
    conflicting = dict(canonical)
    conflicting[aliases[key]] = canonical[key] * 2 + 1

    reply = _call(registry, name, conflicting)
    assert reply.get("ok") is False, (
        f"{name} on {backend} was given {key} and {aliases[key]} with "
        f"different values and picked one silently")


def test_every_shared_calculator_is_covered_or_known_different(registries):
    """A calculator added later must not slip through unexamined.

    pcb_calc_track_current_capacity is listed as a known difference
    rather than an alias: Altium takes length_mils and computes voltage
    drop over a run, the shared build takes delta_t_c and computes
    capacity at a chosen temperature rise. Those are different
    features, not two names for one, so aliasing them would be a lie.
    """
    known_different = {"pcb_calc_track_current_capacity"}
    already_agreed = {"pcb_calc_impedance",
                      "pcb_calc_trace_width_for_impedance",
                      "pcb_calc_length_match"}

    shared = set.intersection(*(set(reg.names) | set(reg.hidden)
                                for reg in registries.values()))
    calculators = {n for n in shared if "_calc_" in n}
    expected = set(_CASES) | known_different | already_agreed
    missing = expected - calculators
    assert not missing, f"missing shared calculators: {sorted(missing)}"
    unexamined = calculators - expected - _single_registration_calculators()
    assert not unexamined, (
        f"these shared calculators have never been checked for spelling "
        f"parity: {sorted(unexamined)}")


def _single_registration_calculators() -> set[str]:
    """Calculators defined ONCE and registered on every backend.

    The spelling problem this file exists for comes from a tool being
    DEFINED TWICE -- once in the Altium surface, once in the shared one
    -- and the two definitions drifting on argument names. A calculator
    that has a single definition cannot drift from itself, so there is
    no pair of spellings to reconcile and an alias entry would be
    inventing one.

    Read from the source rather than listed by hand, so a calculator
    moved into or out of these functions is reclassified without anyone
    remembering to edit this.
    """
    import ast
    from pathlib import Path

    tools = Path(__file__).resolve().parents[1] / "src" / "eda_agent" / "tools"
    names: set[str] = set()
    for file, function in (("calc.py", "register_pcb_calc_tools"),
                           ("toolkit.py", "register_toolkit_tools")):
        tree = ast.parse((tools / file).read_text(encoding="utf-8"))
        found = {
            inner.name
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == function
            for inner in ast.walk(node)
            if isinstance(inner, ast.AsyncFunctionDef)
            and inner.name.startswith("pcb_calc_")
        }
        assert found, (
            f"{function} is gone from tools/{file}. If its calculators moved "
            f"somewhere that defines them per backend, they CAN drift on "
            f"spelling again and belong in _CASES.")
        names |= found
    return names


def test_the_single_registration_set_is_not_silently_empty():
    """The exemption above is only safe while it is derived. An empty
    set would make it a no-op that still reads like a check."""
    names = _single_registration_calculators()
    assert len(names) >= 5, names
    assert all(n.startswith("pcb_calc_") for n in names), names


def test_a_single_registration_calculator_is_not_also_defined_elsewhere(
        registries):
    """The exemption rests on there being ONE definition. If one of
    these names also appears in the Altium-only surface, two definitions
    exist again and the drift this file guards against is back."""
    import ast
    from pathlib import Path

    tools = Path(__file__).resolve().parents[1] / "src" / "eda_agent" / "tools"
    defined_in_pcb = {
        node.name
        for name in ("pcb.py", "pcb_calc.py")
        for node in ast.walk(ast.parse((tools / name).read_text(encoding="utf-8")))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    clashes = sorted(_single_registration_calculators() & defined_in_pcb)
    assert not clashes, (
        f"these are registered for every backend AND defined again in the "
        f"Altium surface, so the two can drift apart: {clashes}")


@pytest.mark.parametrize("name", sorted(_CASES))
def test_the_aliases_are_documented(name, registries):
    """An alias a caller cannot discover is not much of an alias."""
    for backend in _BACKENDS:
        registry = registries[backend]
        doc = registry.hidden[name].description
        for alias in _CASES[name][1].values():
            assert re.search(rf"\b{re.escape(alias)}\b", doc), (
                f"{name} on {backend} accepts {alias} but its docstring "
                f"never mentions it, so an MCP client reading the schema "
                f"cannot find it")
