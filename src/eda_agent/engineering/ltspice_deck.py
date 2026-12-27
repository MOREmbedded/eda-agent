# SPDX-License-Identifier: Apache-2.0
"""Change a netlist before it runs: values, sweeps, extra directives.

``prepare_deck`` also repairs two things LTspice accepts in silence. The
first line of a netlist is its title whatever it says, so a deck that opens
with ``V1 in 0 5`` runs without V1. And a transient waveform is stored
compressed unless ``plotwinsize`` is 0, which moves averages and ripple.
"""
from __future__ import annotations

import re

from .errors import ValidationFailed

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_VALUE = re.compile(r"[^\r\n;]{1,300}")
_PARAM_LINE = re.compile(r"^\s*\.params?\b", re.I)
_TWO_NODE = "RLCVI"
_MAX_SWEEPS = 3                  # LTspice nests no deeper
_MAX_SWEEP_POINTS = 1000


def _looks_like_circuit(line: str) -> bool:
    words = line.split()
    if line.startswith("."):
        return True
    return (len(words) >= 4 and re.fullmatch(r"[A-Za-z][\w\u00a7.]*", words[0]) is not None
            and words[0][0].upper() in "RCLVIDQMJXBEFGHSTUWKOZA"
            and (any(c.isdigit() for c in words[0]) or "0" in words[1:4]))


def _set_parameter(lines: list[str], name: str, value: str) -> bool:
    """Replace a top-level .param; False when the netlist has none by that name."""
    pattern = re.compile(rf"(?<![\w.]){re.escape(name)}\s*=\s*(\{{[^}}]*\}}|'[^']*'|\"[^\"]*\"|[^\s,]+)",
                         re.I)
    depth, inside, found = 0, False, False
    for n, line in enumerate(lines):
        low = line.lstrip().lower()
        if low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        inside = bool(_PARAM_LINE.match(line)) or (inside and low.startswith("+"))
        if inside and depth == 0:
            changed, count = pattern.subn(lambda _m: f"{name}={value}", line)
            if count:
                lines[n], found = changed, True
    return found


def _set_part(lines: list[str], name: str, value: str) -> bool:
    """Replace the value of a top-level R, L, C, V or I."""
    if name[0].upper() not in _TWO_NODE:
        return False
    depth = 0
    for n, line in enumerate(lines[1:], start=1):       # line 0 is the title
        low = line.lstrip().lower()
        if low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        words = line.split()
        if depth == 0 and len(words) >= 4 and words[0].lower() == name.lower():
            # An R, L or C keeps what follows its value (Rser=..., ic=...).
            rest = words[4:] if name[0].upper() in "RLC" else []
            lines[n] = " ".join([*words[:3], value, *rest])
            follow = n + 1
            while name[0].upper() in "VI" and follow < len(lines) \
                    and lines[follow].lstrip().startswith("+"):
                lines[follow] = "*" + lines[follow]
                follow += 1
            return True
    return False


def _clean(name: str, value: object) -> str:
    text = str(value).strip().replace("\u00b5", "u").replace("\u03bc", "u")
    if not _NAME.fullmatch(str(name)):
        raise ValidationFailed(f"{name!r} is not a parameter or part name")
    if not _VALUE.fullmatch(text):
        raise ValidationFailed(f"{name}: the value must be one line of text")
    return text


def prepare_deck(text: str, changes: dict | None = None, sweep: dict | None = None,
                 directives: list[str] | None = None) -> tuple[str, list[str]]:
    """The netlist to run, and notes on what was changed beyond the request.

    ``changes``: {name: value} for a ``.param`` or a top-level R, L, C, V or
    I (``{"vin": "24", "Rload": "2.2"}``). A name the netlist does not have
    is refused, because LTspice would run and ignore it.
    ``sweep``: {name: [values]}, up to three, every combination is run.
    ``directives``: lines to add, such as ``.meas`` or ``.options``.
    """
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").strip("\n").split("\n")
    lines = [ln.replace("\u00b5", "u").replace("\u03bc", "u") for ln in lines]
    if not any(ln.strip() for ln in lines):
        raise ValidationFailed("the netlist is empty")
    notes = []
    if _looks_like_circuit(lines[0].strip()):
        lines.insert(0, "* eda-agent run")
        notes.append("the first line of a netlist is its title and is never simulated; a "
                     "title was put above it")
    while lines and (not lines[-1].strip() or lines[-1].strip().lower() == ".end"):
        lines.pop()
    for name, value in (changes or {}).items():
        value = _clean(name, value)
        if not (_set_parameter(lines, name, value) or _set_part(lines, name, value)):
            raise ValidationFailed(f"the netlist has no .param or top-level R, L, C, V or I "
                                   f"named {name}")
    if len(sweep or {}) > _MAX_SWEEPS:
        raise ValidationFailed(f"LTspice steps at most {_MAX_SWEEPS} parameters at once")
    total, added = 1, []
    for name, values in (sweep or {}).items():
        if not isinstance(values, (list, tuple)) or not values:
            raise ValidationFailed(f"{name}: give a list of values to step through")
        listed = [_clean(name, v) for v in values]
        if any(re.search(r"\s", v) for v in listed):
            raise ValidationFailed(f"{name}: a stepped value must be a plain number")
        total *= len(listed)
        swept = name
        if not _set_parameter(lines, name, listed[0]):
            swept = f"sweep_{name}"
            if not _set_part(lines, name, "{" + swept + "}"):
                raise ValidationFailed(f"the netlist has no .param or top-level R, L, C, V "
                                       f"or I named {name}")
        added.append(f".step param {swept} list {' '.join(listed)}")
    if total > _MAX_SWEEP_POINTS:
        raise ValidationFailed(f"{total} runs is more than the {_MAX_SWEEP_POINTS} allowed")
    for line in directives or []:
        line = str(line).strip()
        if not _VALUE.fullmatch(line) or not line.startswith((".", "+", "*")):
            raise ValidationFailed(f"{line!r} is not a directive: one line starting with a dot")
        added.append(line)
    lines += added
    whole = "\n".join(lines)
    if re.search(r"^\s*\.tran\b", whole, re.I | re.M) and "plotwinsize" not in whole.lower():
        lines.append(".options plotwinsize=0")
    return "\n".join([*lines, ".end", ""]), notes
