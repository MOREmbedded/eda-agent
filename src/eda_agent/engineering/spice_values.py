# SPDX-License-Identifier: Apache-2.0
"""Turn the value on a schematic into the value SPICE needs.

A schematic and SPICE use the same letters for different things, and SPICE
reports no error when it reads the wrong one:

* ``1M`` on a resistor is a megohm; SPICE reads one milliohm;
* ``1F`` on a capacitor is a farad; SPICE reads one femtofarad;
* ``4.7`` followed by a micro sign may not survive the file's encoding;
* ``100nF 50V X7R 0402`` leaves three stray words on the line.

``to_spice`` reads the value the way the schematic means it and writes it so
that it cannot be read otherwise. What it cannot read it refuses.
"""
from __future__ import annotations

import re

_UNITS = {"R": r"ohms?|r|\u03a9|\u2126", "C": r"farads?|f", "L": r"henrys?|henries|h"}
_NUMBER = r"[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:e[-+]?\d+)?"
_PREFIX = r"meg|mega|[tgkmunp\u00b5\u03bc]"
#: 4K7, 2R2, 4n7, 1M5, 4u7F: the letter stands where the point would.
_LETTER_POINT = re.compile(r"(\d+)(meg|[rtgkmunplfh\u00b5\u03bc\u03a9\u2126])(\d+)", re.I)
_MULTIPLIER = {"t": 1e12, "g": 1e9, "meg": 1e6, "mega": 1e6, "k": 1e3, "m": 1e-3,
               "u": 1e-6, "\u00b5": 1e-6, "\u03bc": 1e-6, "n": 1e-9, "p": 1e-12, "": 1.0}
_ENGINEERING = ((1e12, "T"), (1e9, "G"), (1e6, "Meg"), (1e3, "k"), (1.0, ""), (1e-3, "m"),
                (1e-6, "u"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f"))
_NOT_FITTED = re.compile(r"(?<![A-Za-z0-9])(?:DNP|DNF|DNI|DNM|DO\s+NOT\s+(?:POPULATE|FIT|"
                         r"INSTALL|MOUNT)|NOT\s+(?:FITTED|POPULATED|MOUNTED))(?![A-Za-z0-9])", re.I)
#: Short forms that count only alone: "100 NF" is a capacitance.
_NOT_FITTED_ALONE = frozenset({"NF", "NM", "NC", "N/F", "N/M", "N/C"})


def not_fitted(*texts: object) -> bool:
    """Whether a value or comment says the part is left off the board."""
    return any(_NOT_FITTED.search(str(t or ""))
               or str(t or "").strip().upper() in _NOT_FITTED_ALONE for t in texts)


def _multiplier(prefix: str, element: str) -> float:
    if prefix == "M" and element == "R":
        return 1e6                       # nobody writes a milliohm with a capital
    return _MULTIPLIER[prefix.lower()]


def _read_word(word: str, element: str) -> float | None:
    """The number in one word such as 10k, 4K7, 100nF, 1MOhm, 10mR; else None."""
    unit = _UNITS[element]
    if re.match(r"\d{1,3},\d{3}(?!\d)", word):
        return None                      # 1,000: a thousand or one, nobody can tell
    hit = re.fullmatch(rf"({_NUMBER})({_PREFIX})?({unit})?", word, re.I)
    if hit:
        return float(hit.group(1).replace(",", ".")) * _multiplier(hit.group(2) or "", element)
    if element == "R" and re.fullmatch(r"R0\d+", word, re.I):
        return float("0." + word[1:])    # R005 on a shunt is 5 milliohm
    hit = _LETTER_POINT.match(word)
    if hit and re.fullmatch(rf"(?:{unit})?", word[hit.end():], re.I):
        letter = hit.group(2)
        if re.fullmatch(unit, letter, re.I):
            scale = 1.0
        elif letter.lower() in _MULTIPLIER:
            scale = _multiplier(letter, element)
        elif letter.lower() == "l" and element == "R":
            scale = 1e-3                  # IEC 60062: L is milliohm on current sensors
        else:
            return None
        return float(f"{hit.group(1)}.{hit.group(3)}") * scale
    return None


def read_value(text: object, element: str) -> float | None:
    """The value of an R, C or L in ohms, farads or henries, or None.

    The first word decides (``100nF 50V X7R``, ``10k/1%``). When it is not a
    value (``RES 10k 0402``), a single later word that carries a prefix or a
    unit does; a bare number there could be a package size, so it does not.
    """
    element = element.upper()
    if element not in _UNITS:
        raise ValueError("element is R, C or L")
    whole = str(text or "").strip()
    if not whole:
        return None
    # "10 k" and "100 nF": a number and its unit written apart.
    whole = re.sub(rf"^({_NUMBER})\s+((?:{_PREFIX})?(?:{_UNITS[element]})|{_PREFIX})(?![A-Za-z0-9])",
                   r"\1\2", whole, flags=re.I)
    words = [w for w in re.split(r"[\s/;|_()]+|,(?!\d)", whole) if w]
    if not words or "@" in whole:        # 600R@100MHz is an impedance, not a value
        return None
    first = _read_word(words[0], element)
    if first is not None:
        return first
    if words[0][0].isdigit():
        return None
    found = {v for w in words[1:] if not re.fullmatch(_NUMBER, w)
             for v in [_read_word(w, element)] if v is not None}
    return found.pop() if len(found) == 1 else None


def format_value(value: float) -> str:
    """A number in SPICE notation, with Meg for 1e6."""
    if value == 0:
        return "0"
    size = abs(value)
    for scale, letter in _ENGINEERING:
        if size >= scale * 0.9999999999:
            return f"{value / scale:.10g}{letter}"
    return f"{value:.10g}"


def to_spice(text: object, element: str) -> tuple[str, str]:
    """(value for the deck, problem). One of the two is empty.

    Text that is already SPICE's own language, a ``{parameter}`` or a
    ``name=value`` list, is passed through.
    """
    whole = str(text or "").strip()
    if "{" in whole or "=" in whole:
        return ascii_only(whole), ""
    value = read_value(whole, element)
    if value is None:
        return "", f"{whole!r} is not a value SPICE can use for {element}"
    if value < 0:
        return "", f"{whole!r} is negative"
    if element == "C" and value >= 1 and not re.search(r"f", whole, re.I):
        return "", f"{whole!r} has no unit; as written it is {value:g} farad"
    if element == "R" and value == 0:
        return "1m", ""                    # a jumper; SPICE has no use for 0 ohm
    return format_value(value), ""


def ascii_only(text: str) -> str:
    """Micro and ohm signs in the letters every SPICE reads the same way."""
    return (text.replace("\u00b5", "u").replace("\u03bc", "u")
            .replace("\u03a9", "").replace("\u2126", ""))
