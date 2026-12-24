# SPDX-License-Identifier: Apache-2.0
"""Trace impedance for layout work: one call, mils in, ohms out.

The routing brief, the routing review, the rule writers and the plain
calculators ask the same two questions many times over: what does this
width give on this layer, and what width gives this target. This module
answers both from the boundary-element solver behind the impedance page,
so a width the router uses and a width the page shows are one number.

    line = Line("microstrip", h=4.0, er=4.2, t=1.4)
    impedance(line, 7.0)["z0"]             # one trace
    impedance(line, 5.0, gap=6.0)["zdiff"] # a pair
    width_for(line, 90.0, gap=6.0)         # mils, or None

Figures are the lossless ones fabs quote, at the Er given. Answers are
cached; a first solve takes a few hundredths to a few tenths of a second.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from ...units import OZ_TO_MILS
from . import bem
from . import fdsolver as fd
from .core import MIL

#: Solder mask taken over an outer layer when the stackup does not say.
MASK_MILS = 0.6
MASK_ER = 3.5
#: The widths a target is looked for in: mils, and dielectric heights.
W_MIN, W_MAX_H = 0.5, 50.0


@dataclass(frozen=True)
class Line:
    """A layer's surroundings, lengths in mils.

    ``microstrip``: ``h`` of dielectric ``er`` down to the plane, solder
    mask ``mask`` over the copper (0 for bare). ``stripline``: ``h`` and
    ``er`` below the trace, ``h2`` and ``er2`` from its top face to the
    plane above (0 takes the values below). ``etch`` is how much narrower
    the top of the trace is in total.
    """

    kind: str
    h: float
    er: float
    t: float = OZ_TO_MILS
    h2: float = 0.0
    er2: float = 0.0
    mask: float = MASK_MILS
    mask_er: float = MASK_ER
    etch: float = 0.0

    def __post_init__(self) -> None:
        if self.kind not in ("microstrip", "stripline"):
            raise ValueError("a line is a microstrip or a stripline")
        if not (self.h > 0 and self.er >= 1.0 and self.t >= 0 and self.mask >= 0):
            raise ValueError("a line needs a dielectric height above 0 and an Er of at least 1")


def _section(line: Line, w: float, gap: Optional[float]) -> fd.CrossSection:
    from .impedance import _metal
    h, t, W, etch = line.h * MIL, line.t * MIL, w * MIL, min(line.etch, 0.9 * w) * MIL
    xs = [0.0] if gap is None else [-(gap * MIL + W) / 2, (gap * MIL + W) / 2]
    metals = [_metal(x, W, h, t, etch, i) for i, x in enumerate(xs)]
    if line.kind == "microstrip":
        coat = [fd.Conformal(h, line.mask * MIL, line.mask_er)] if line.mask > 0 else []
        return fd.CrossSection(metals, [fd.Dielectric(0.0, h, line.er)], coat, ground_bottom=0.0)
    top = h + t + (line.h2 or line.h) * MIL
    return fd.CrossSection(metals, [fd.Dielectric(0.0, h, line.er),
                                    fd.Dielectric(h, top, line.er2 or line.er)],
                           ground_bottom=0.0, ground_top=top)


@lru_cache(maxsize=4096)
def _figures(line: Line, w: float, gap: Optional[float], refine: bool) -> tuple[float, float]:
    s = bem.solve(_section(line, w, gap), refine=refine, loss=False)
    c, c0 = s.C[0, 0], s.C0[0, 0]
    if gap is not None:
        c, c0 = c - s.C[0, 1], c0 - s.C0[0, 1]
    return 1.0 / (fd.C0 * math.sqrt(c * c0)), float(c / c0)


def impedance(line: Line, width: float, gap: Optional[float] = None) -> dict[str, float]:
    """``z0`` of one trace, or ``zdiff`` and ``zodd`` of a pair ``gap`` apart,
    with ``er_eff`` and ``delay_ps_per_in`` of that mode."""
    if width <= 0 or (gap is not None and gap <= 0):
        raise ValueError("the width and the gap must be more than 0")
    z, ee = _figures(line, round(width, 4), None if gap is None else round(gap, 4), True)
    out = {"er_eff": ee, "delay_ps_per_in": math.sqrt(ee) / fd.C0 * 1000.0 * MIL * 1e12}
    out.update({"z0": z} if gap is None else {"zodd": z, "zdiff": 2.0 * z})
    return out


@lru_cache(maxsize=1024)
def width_for(line: Line, target: float, gap: Optional[float] = None) -> Optional[float]:
    """The width in mils that gives ``target`` ohms (differential with a
    ``gap``), or None if no width does."""
    if target <= 0:
        raise ValueError("the target impedance must be more than 0")
    want = math.log(target if gap is None else target / 2.0)

    def f(x: float, refine: bool = False) -> float:
        return math.log(_figures(line, math.exp(x), gap, refine)[0]) - want

    lo, hi = math.log(W_MIN), math.log(max(W_MAX_H * line.h, 4.0 * W_MIN))
    # Impedance falls steadily with width: step out from a mid guess until
    # the target is bracketed, then close in by regula falsi.
    x = math.log(max(line.h, 2.0 * W_MIN))
    y = f(x)
    step = 0.7 if y > 0 else -0.7
    while True:
        x2 = min(max(x + step, lo), hi)
        if x2 == x:
            return None
        y2 = f(x2)
        if (y > 0) != (y2 > 0):
            break
        x, y = x2, y2
        step *= 1.6
    a, fa, b, fb = x, y, x2, y2
    slope = (fb - fa) / (b - a)
    for _ in range(30):
        m = b - fb * (b - a) / (fb - fa)
        fm = f(m)
        if (fm > 0) == (fb > 0):
            fa *= 0.5                   # Illinois: keeps both ends moving
        else:
            a, fa = b, fb
        b, fb = m, fm
        if abs(fm) < 1e-3:
            break
    # The search ran on the coarse panels; the last steps use the full solve.
    x, y = b, f(b, True)
    for _ in range(8):
        if abs(y) < 2e-5:
            break
        x2 = x - y / slope
        y2 = f(x2, True)
        if abs(y) > 1e-3 and y2 != y:
            slope = (y2 - y) / (x2 - x)
        x, y = x2, y2
    return math.exp(x)
