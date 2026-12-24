# SPDX-License-Identifier: Apache-2.0
"""Dispersion of microstrip lines and pairs, from a full-wave solve.

A quasi-static solver takes the field of the line to be the field at DC.
On an outer layer the wave is not quite TEM: as frequency rises the field
draws into the dielectric, and Er_eff and Z0 climb. This module gives by
how much, as the ratio of a full-wave result to the same result at DC, to
be put on top of the quasi-static solver's answer, which carries what this
one leaves out: the copper's thickness and shape.

The method is the spectral-domain (immittance) approach. Along the layers
every plane wave splits into a TM and a TE part, each seeing the stack as
a ladder of transmission lines, so the layers are exact. The current on
the strip is a Chebyshev series, along the line and across it, with the
edge singularity built in. With J the current's transform, a = the
transverse wavenumber, b the propagation constant and z^2 = a^2 + b^2,
the mode is where

    integral of [ (b Jz + a Jx)^2 / Ytm - k0^2 (a Jz - b Jx)^2 / Yte ] / z^2 da

is stationary and zero. A pair is solved as its even and its odd half.

Z0 off DC needs a definition. This is the power-current one, 2 P / |I|^2,
the usual choice for microstrip; the power follows from the derivative of
the integral with b.

References: Itoh, IEEE Trans. MTT-28 (1980) 733; Jansen, IEEE Trans.
MTT-33 (1985) 1043.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Sequence

import numpy as np

from .fdsolver import C0

#: Chebyshev terms along the line and across it.
TERMS = 6
#: The integral stops after this many oscillations of the edge.
_REACH = 60.0


def _ladder(gamma0, layers, closed: bool, z2, k2):
    """TM and TE admittance (scaled) seen from the strip into ``layers``
    [(thickness, er), ...], a plane behind them or air to infinity."""
    tm = te = None
    if not closed:
        tm, te = 1.0 / gamma0, gamma0
    for d, er in reversed(layers):
        g = np.sqrt((z2 - er * k2).astype(complex))
        g = np.where(np.abs(g) < 1e-9 / d, 1e-9 / d, g)
        th, y = np.tanh(g * d), er / g
        tm = y / th if tm is None else y * (tm + y * th) / (y + tm * th)
        te = g / th if te is None else g * (te + g * th) / (g + te * th)
    return tm.real, te.real


class _Line:
    def __init__(self, w: float, s: float, below, above, top_ground: bool, odd: bool):
        from scipy.special import jv
        self.below, self.above, self.top = below, above, top_ground
        half = w / 2
        centre = (w + s) / 2 if s > 0 else 0.0
        step = math.pi / (centre + half) / 2
        edges = np.concatenate([[0.0], np.geomspace(1e-5, 1.0, 16),
                                np.arange(2.0, _REACH * math.pi / half / step)]) * step
        x, wt = np.polynomial.legendre.leggauss(6)
        mid, h = (edges[1:] + edges[:-1]) / 2, (edges[1:] - edges[:-1]) / 2
        self.a = (mid[:, None] + h[:, None] * x).ravel()
        self.wt = (h[:, None] * wt).ravel()
        # A single line is an even one centred on the axis.
        wave = np.exp(1j * self.a * centre)
        jz, jx = [], []
        for n in range(TERMS if s > 0 else 2 * TERMS):
            if s <= 0 and n % 2:
                continue
            b = jv(n, self.a * half)
            f = 1j ** n * b * wave
            jz.append(f.imag if odd else f.real)
            if n:
                f = 1j ** (n - 1) * n * b / (self.a * half) * wave
                jx.append((f.real if odd else f.imag) * half)
        self.jz, self.jx = np.array(jz), np.array(jx)

    def reaction(self, e: float, k0: float) -> float:
        """The integral over k0^2 for Er_eff ``e`` and unit current, the
        current's shape chosen to make it stationary."""
        k2 = k0 * k0
        z2 = self.a ** 2 + e * k2
        g0 = np.sqrt(np.maximum(z2 - k2, 1e-300))
        tb, eb = _ladder(g0, self.below, True, z2, k2)
        ta, ea = _ladder(g0, self.above, self.top, z2, k2)
        root = math.sqrt(e)
        charge = np.concatenate([root * self.jz, self.a * self.jx])
        flux = np.concatenate([self.a * self.jz, -root * k2 * self.jx])
        m = ((charge * (self.wt / z2 / (tb + ta))) @ charge.T
             - (flux * (self.wt / z2 / (eb + ea))) @ flux.T)
        unit = np.zeros(len(m))
        unit[0] = 1.0
        return 1.0 / np.linalg.solve(m, unit)[0]

    def mode(self, k0: float, guess: float) -> tuple[float, float]:
        """(Er_eff, a number proportional to the power-current Z0)."""
        e0, e1 = guess, guess * 1.01
        r0, r1 = self.reaction(e0, k0), self.reaction(e1, k0)
        for _ in range(30):
            slope = (r1 - r0) / (e1 - e0)
            e0, r0, e1 = e1, r1, max(e1 - r1 / slope, 1.0 + 1e-6)
            if abs(e1 - e0) < 1e-9 * e1:
                break
            r1 = self.reaction(e1, k0)
        else:
            raise ArithmeticError("the full-wave mode search did not converge")
        d = 1e-4 * e1
        slope = (self.reaction(e1 + d, k0) - self.reaction(e1 - d, k0)) / (2 * d)
        return e1, math.sqrt(e1) * slope


@lru_cache(maxsize=512)
def _ratios(w, s, below, above, top_ground, odd, f) -> tuple[float, float]:
    line = _Line(w, s, below, above, top_ground, odd)
    e0, z0 = line.mode(0.0, sum(er for _, er in below) / len(below) * 0.7 + 0.3)
    ef, zf = line.mode(2 * math.pi * f / C0, e0)
    return ef / e0, zf / z0


def dispersion(w: float, f: float, below: Sequence[tuple[float, float]],
               above: Sequence[tuple[float, float]] = (), s: float = 0.0,
               odd: bool = False, top_ground: bool = False) -> tuple[float, float]:
    """(Er_eff at ``f`` over Er_eff at DC, the same for Z0).

    A strip of width ``w``, or the even or ``odd`` mode of two of them
    with ``s`` between, on ``below`` [(thickness, er), ...] down to a
    plane and under ``above`` up to air, or to a plane (``top_ground``).
    Metres and Hz.
    """
    if f <= 0:
        return 1.0, 1.0
    return _ratios(w, s, tuple(below), tuple(above), top_ground, odd, f)
