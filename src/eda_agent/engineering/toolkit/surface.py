# SPDX-License-Identifier: Apache-2.0
"""Surface impedance of a real trace face: copper, plating, roughness.

A solver that knows the current on every face still needs what each face
does to that current. Here a face is a stack of metal layers, outermost
first, over the copper body:

    Z(k) = eta_k (Z(k+1) + eta_k tanh(g_k d_k)) / (eta_k + Z(k+1) tanh(g_k d_k))
    eta = g rho,   g = sqrt(j w mu / rho)

which is exact for a plane wave entering a flat layered metal. The copper
body itself is taken to its middle, where the fields from its two faces
meet, so the resistance levels off as the skin depth grows instead of
falling to zero.

NICKEL. Electroless nickel under gold is ferromagnetic at board
frequencies. Its permeability follows the Landau-Lifshitz resonance

    mu(f) = mu_h + (mu_l - mu_h) (f0^2 + j f dc) / (f0^2 + 2 j f dc - f^2)

with the figures Shlepnev and McMorrow identified from measured ENIG
microstrip (IEEE EMC Symposium 2011): mu_l 6, mu_h 2, f0 2.6 GHz,
dc/f0 0.18, resistivity 1.0e-7 ohm m. Other baths differ, and published
resistivities spread over a decade (high-phosphorus nickel is close to
non-magnetic and far more resistive), so both can be overridden.

A finish only coats copper that is bare when it is plated. Under solder
mask on bare copper, the normal build, the trace has none.

ROUGHNESS. The Huray sum in its causal (complex) form adds inductance
with the resistance; its real part on a smooth resistive surface is
exactly the usual Huray factor. The cannonball version takes its spheres
from Rz (Simonovich): 14 spheres of radius Rz / 16.73 on a (6 r)^2 tile.
"""
from __future__ import annotations

import cmath
import math
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from . import tline

MU0 = tline.MU0


@dataclass(frozen=True)
class Metal:
    rho: float
    mu_l: float = 1.0
    mu_h: float = 1.0
    f0: float = 0.0
    damping: float = 0.0          # dc / f0

    def mu(self, f: float) -> complex:
        if self.f0 <= 0 or self.mu_l == self.mu_h:
            return complex(self.mu_l)
        dc = self.damping * self.f0
        return self.mu_h + (self.mu_l - self.mu_h) * (self.f0 ** 2 + 1j * f * dc) / (
            self.f0 ** 2 + 2j * f * dc - f * f)


COPPER = Metal(tline.RHO_CU)
GOLD = Metal(2.44e-8)
SILVER = Metal(1.59e-8)
TIN = Metal(1.15e-7)
PALLADIUM = Metal(1.05e-7)
SOLDER = Metal(1.32e-7)
NICKEL = Metal(1.0e-7, 6.0, 2.0, 2.6e9, 0.18)

#: finish -> its layers, outermost first, as (metal name, default thickness m).
FINISHES: dict[str, list[tuple[str, float]]] = {
    "none": [],
    "enig": [("gold", 0.05e-6), ("nickel", 5e-6)],
    "enepig": [("gold", 0.05e-6), ("palladium", 0.1e-6), ("nickel", 5e-6)],
    "hard_gold": [("gold", 1.0e-6), ("nickel", 5e-6)],
    "silver": [("silver", 0.2e-6)],
    "tin": [("tin", 1.0e-6)],
    "hasl": [("solder", 10e-6)],
}
_METALS = {"gold": GOLD, "nickel": NICKEL, "silver": SILVER, "tin": TIN,
           "palladium": PALLADIUM, "solder": SOLDER}


def finish_layers(finish: str, nickel_t: Optional[float] = None,
                  nickel_rho: Optional[float] = None, magnetic: bool = True
                  ) -> list[tuple[Metal, float]]:
    """The plated layers of ``finish``, outermost first."""
    if finish not in FINISHES:
        raise ValueError(f"unknown surface finish {finish!r}; use one of {', '.join(FINISHES)}")
    out = []
    for name, t in FINISHES[finish]:
        m = _METALS[name]
        if name == "nickel":
            t = nickel_t if nickel_t is not None else t
            rho = nickel_rho or m.rho
            m = Metal(rho, m.mu_l, m.mu_h, m.f0, m.damping) if magnetic else Metal(rho)
        if t > 0:
            out.append((m, t))
    return out


def layered(f: float, layers: Sequence[tuple[Metal, float]], body: Metal = COPPER,
            half_thickness: float = math.inf) -> complex:
    """Surface impedance (ohm per square) at ``f`` of layers over a body."""
    def pair(m: Metal) -> tuple[complex, complex]:
        g = cmath.sqrt(2j * math.pi * f * MU0 * m.mu(f) / m.rho)
        return g, g * m.rho

    def tanh(x: complex) -> complex:
        return 1.0 + 0j if x.real > 30 else cmath.tanh(x)

    g, eta = pair(body)
    z = eta if math.isinf(half_thickness) else eta / tanh(g * half_thickness)
    for m, t in reversed(list(layers)):
        g, eta = pair(m)
        th = tanh(g * t)
        z = eta * (z + eta * th) / (eta + z * th)
    return z


def cannonball(rz: float) -> tuple[float, float]:
    """(sphere radius, surface ratio N 4 pi r^2 / A) of the cannonball stack."""
    return rz / 16.73, 14.0 * 4.0 * math.pi / 36.0


def rough(f: float, model: str, *, rq: float = 0.0, radius: float = 0.0, sr: float = 0.0,
          rz: float = 0.0, rf: float = 2.0, rho: float = tline.RHO_CU) -> complex:
    """Factor on the smooth surface impedance. Complex for the Huray forms."""
    if model == "none" or f <= 0:
        return 1.0 + 0j
    d = tline.skin_depth(f, rho)
    if model == "cannonball":
        if rz <= 0:
            return 1.0 + 0j
        radius, sr = cannonball(rz)
    if model in ("huray", "cannonball"):
        if sr <= 0 or radius <= 0:
            return 1.0 + 0j
        return 1.0 + 1.5 * sr / (1.0 + (1.0 - 1j) * d / (2.0 * radius))
    if model == "modified_hammerstad":
        return complex(1.0 + (rf - 1.0) * 2.0 / math.pi * math.atan(1.4 * (rq / d) ** 2))
    return complex(tline.rough_factor(f, model, rq=rq))


def faces(f: float, a: dict[str, Any], t: float,
          layers: Sequence[tuple[Metal, float]] = ()) -> dict[str, complex]:
    """Surface impedance of each face of a trace and of the planes.

    The bottom face, pressed into the laminate, never carries the finish.
    With ``rough_faces`` = "bottom" only it and the planes are rough.
    """
    k = rough(f, a.get("roughness") or "none", rq=a.get("rq") or 0.0,
              radius=a.get("huray_radius") or 0.0, sr=a.get("huray_sr") or 0.0,
              rz=a.get("rz") or 0.0, rf=a.get("rough_rf") or 2.0)
    half = 0.5 * t if t > 0 else math.inf
    bare = layered(f, (), half_thickness=half)
    outer = layered(f, layers, half_thickness=half)
    k_outer = k if (a.get("rough_faces") or "all") == "all" else 1.0
    return {"bottom": bare * k, "side": outer * k_outer, "top": outer * k_outer,
            "plane": layered(f, (), half_thickness=t or math.inf) * k}
