# SPDX-License-Identifier: Apache-2.0
"""A 2D boundary-element field solver for PCB transmission lines.

This is the main engine of the impedance calculators. It takes the same
:class:`~.fdsolver.CrossSection` as the finite-difference solver and
shares nothing else with it: no volume grid, no outer box and a different
unknown. Two solvers that agree on a real stackup without sharing a
method are the check that neither can give alone.

METHOD. The unknown is the total charge (free plus polarisation) on every
conductor face and every dielectric interface. In vacuum with that charge
the potential is an integral of the logarithm of distance, so

* on a conductor the potential equals the conductor's voltage;
* on an interface between er1 and er2 the normal displacement is
  continuous, which ties the local charge to the normal field there.

Reference planes enter through image charges, exactly: one image for a
microstrip, the full periodic image series (a ratio of sinh functions)
for a stripline. Sloped trace walls are straight panels, so an etched
trapezoid is modelled as it is and not as a staircase.

The integrals over each straight panel are closed form. Panels shrink
towards every corner and wherever two surfaces come close (a thin solder
mask, a narrow gap): a panel is never longer than a fixed fraction of its
distance to the next surface. Halving that fraction and extrapolating
gives the answer and an estimate of what is left.

Dielectric loss is not a perturbation here: the permittivities are
complex, so C* = C - jG/w comes out of one solve. The vacuum solve gives
the inductance and the surface current density on each face of each
conductor and on the planes, which is what the conductor loss and the
internal inductance are integrated from, face by face. The outer faces of
a trace can then carry a plated finish while the face on the laminate
carries the foil's tooth.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np
from scipy.linalg import lu_factor, lu_solve

from . import fdsolver as fd

EPS0, MU0, C0 = fd.EPS0, fd.MU0, fd.C0

#: Longest panel as a fraction of its distance to the nearest other surface.
KAPPA = 0.9
#: Smallest panel, as a fraction of the smallest feature. Dielectric
#: corners need the same as copper ones: most of them touch copper, and
#: a coarser value there moved real sections by 0.05 %.
H_MIN = {"metal": 5e-4, "sheet": 1e-4, "diel": 5e-4}
#: How far interfaces are followed sideways, in structure heights.
REACH = 60.0
#: Largest dense system attempted (memory grows as its square).
MAX_PANELS = 6000

FACES = ("bottom", "side", "top", "plane")


class TooManyPanels(ValueError):
    """The section is too extreme for a dense boundary solve."""


@dataclass
class _Seg:
    a: complex
    b: complex
    kind: str             # "metal", "sheet" or "diel"
    net: int = -1         # conductor index, -1 for ground copper
    face: str = ""


@dataclass
class BemSolution:
    C: np.ndarray                     # F/m
    C0: np.ndarray                    # F/m, in vacuum
    G: np.ndarray                     # S/m per rad/s
    L: np.ndarray                     # H/m, external
    #: face -> (n, n) matrix W: the integral of J_i J_j dl over that face
    #: with line i (and j) carrying the current of a 1 V vacuum excitation.
    j2: dict
    nodes: int
    nets: list[int]
    extrapolation: float = 0.0
    xs: Optional[fd.CrossSection] = None
    open_ref: bool = False
    extra: dict = field(default_factory=dict)


# ------------------------------------------------------------- geometry

def _eps_at(xs: fd.CrossSection, x: np.ndarray, y: np.ndarray, eps: Sequence[complex]
            ) -> np.ndarray:
    """Permittivity at points; ``eps`` lists the slabs' and then the coatings'."""
    out = np.ones(x.shape, dtype=complex)
    for k, d in enumerate(xs.dielectrics):
        out[(y > d.y0) & (y < d.y1)] = eps[k]
    for k, c in enumerate(xs.coatings):
        out[fd.coating_region(xs, c, x, y)] = eps[len(xs.dielectrics) + k]
    return out


def _metal_segments(m: fd.Metal) -> list[_Seg]:
    t0, t1 = m.top()
    if m.y1 - m.y0 <= 0:
        return [_Seg(complex(m.x0, m.y0), complex(m.x1, m.y0), "sheet", m.net, "top")]
    p = [complex(m.x0, m.y0), complex(m.x1, m.y0), complex(t1, m.y1), complex(t0, m.y1)]
    # Counter-clockwise, so the outward normal is on the right of a -> b.
    return [_Seg(p[0], p[1], "metal", m.net, "bottom"), _Seg(p[1], p[2], "metal", m.net, "side"),
            _Seg(p[2], p[3], "metal", m.net, "top"), _Seg(p[3], p[0], "metal", m.net, "side")]


def _breaks(xs: fd.CrossSection, reach_lo: float, reach_hi: float):
    bx = {reach_lo, reach_hi}
    by = set()
    for d in xs.dielectrics:
        by |= {d.y0, d.y1}
    for c in xs.coatings:
        cx, cy = fd.coating_breaks(xs, c)
        bx |= set(cx)
        by |= set(cy)
    def uniq(v, lo, hi):
        v = np.array(sorted(q for q in v if lo <= q <= hi))
        tol = 1e-9 * max(hi - lo, 1e-9)
        return v[np.concatenate([[True], np.diff(v) > tol])]
    return bx, by, uniq


def _segments(xs: fd.CrossSection) -> list[_Seg]:
    """Every surface that carries charge, cut where materials change."""
    lines = [m for m in xs.metals if m.net >= 0] or xs.metals
    ys = [v for d in xs.dielectrics for v in (d.y0, d.y1)] + \
         [v for m in xs.metals for v in (m.y0, m.y1)]
    lo = xs.ground_bottom if xs.ground_bottom is not None else min(ys)
    hi = xs.ground_top if xs.ground_top is not None else max(ys)
    height = max(hi - lo, 1e-9)
    # Between two planes the field dies off exponentially; over one it
    # falls as a power, so its interfaces are followed much further.
    far = (12.0 if xs.ground_bottom is not None and xs.ground_top is not None else REACH) * height
    xmin = min(min(m.x0, m.top()[0]) for m in lines)
    xmax = max(max(m.x1, m.top()[1]) for m in lines)
    allx0 = min(min(m.x0, m.top()[0]) for m in xs.metals)
    allx1 = max(max(m.x1, m.top()[1]) for m in xs.metals)
    xl = min(xmin - far, allx0 - 4 * height)
    xr = max(xmax + far, allx1 + 4 * height)
    bx, by, uniq = _breaks(xs, xl, xr)
    X = uniq(bx, xl, xr)
    Ylo = xs.ground_bottom if xs.ground_bottom is not None else min(by, default=lo) - height
    Yhi = xs.ground_top if xs.ground_top is not None else max(by, default=hi) + height
    Y = uniq(by | {Ylo, Yhi}, Ylo, Yhi)
    n = len(xs.dielectrics) + len(xs.coatings)
    # Material identity by position, not by value, then compared by value.
    er = [d.er for d in xs.dielectrics] + [c.er for c in xs.coatings]
    td = [d.tand for d in xs.dielectrics] + [c.tand for c in xs.coatings]
    ident = np.array([complex(e, -e * t) for e, t in zip(er, td)]) if n else np.zeros(0)
    cx, cy = 0.5 * (X[:-1] + X[1:]), 0.5 * (Y[:-1] + Y[1:])
    CX, CY = np.meshgrid(cx, cy, indexing="ij")
    M = _eps_at(xs, CX, CY, ident)
    out: list[_Seg] = []
    tol = 1e-9 * height

    def span_at(m: fd.Metal, y: float):
        """x extent of metal ``m`` at height ``y``, or None."""
        if not m.y0 - tol <= y <= m.y1 + tol:
            return None
        t0, t1 = m.top()
        fr = 0.0 if m.y1 - m.y0 <= 0 else min(max((y - m.y0) / (m.y1 - m.y0), 0.0), 1.0)
        return m.x0 + (t0 - m.x0) * fr, m.x1 + (t1 - m.x1) * fr

    def cut(lo_, hi_, holes):
        parts = [(lo_, hi_)]
        for h0, h1 in holes:
            nxt = []
            for p0, p1 in parts:
                if h1 <= p0 + tol or h0 >= p1 - tol:
                    nxt.append((p0, p1))
                    continue
                if h0 > p0 + tol:
                    nxt.append((p0, h0))
                if h1 < p1 - tol:
                    nxt.append((h1, p1))
            parts = nxt
        return parts

    # Horizontal interfaces, merged along x where nothing changes.
    for j in range(1, len(Y) - 1):
        i = 0
        while i < len(X) - 1:
            if M[i, j - 1] == M[i, j]:
                i += 1
                continue
            k = i
            while k + 1 < len(X) - 1 and M[k + 1, j - 1] == M[i, j - 1] and M[k + 1, j] == M[i, j]:
                k += 1
            holes = [s for s in (span_at(m, Y[j]) for m in xs.metals) if s]
            for p0, p1 in cut(X[i], X[k + 1], holes):
                out.append(_Seg(complex(p0, Y[j]), complex(p1, Y[j]), "diel"))
            i = k + 1
    # Vertical interfaces (the sides of a conformal coating).
    for i in range(1, len(X) - 1):
        for j in range(len(Y) - 1):
            if M[i - 1, j] == M[i, j]:
                continue
            holes = []
            for m in xs.metals:
                if m.y1 - m.y0 <= 0:
                    continue
                g = np.linspace(m.y0, m.y1, 257)
                inside = [y for y in g if span_at(m, y)[0] - tol < X[i] < span_at(m, y)[1] + tol]
                if inside:
                    holes.append((min(inside), max(inside)))
            for p0, p1 in cut(Y[j], Y[j + 1], holes):
                out.append(_Seg(complex(X[i], p0), complex(X[i], p1), "diel"))
    # Conductor faces, cut where an interface meets them.
    for m in xs.metals:
        for s in _metal_segments(m):
            cuts = {0.0, 1.0}
            d = s.b - s.a
            if abs(d.imag) > tol:
                cuts |= {(y - s.a.imag) / d.imag for y in Y}
            if abs(d.real) > tol:
                cuts |= {(x - s.a.real) / d.real for x in X}
            c = sorted(q for q in cuts if 0.0 <= q <= 1.0)
            if s.kind == "metal":
                # Keep a cut only where the material outside changes.
                out_n = -1j * d / abs(d) * 1e-6 * height

                def outside(q):
                    z = s.a + d * q + out_n
                    return _eps_at(xs, np.array([z.real]), np.array([z.imag]), ident)[0]
                keep = [q for q0, q, q1 in zip(c, c[1:], c[2:]) if q1 - q0 > 1e-9
                        and outside(0.5 * (q0 + q)) != outside(0.5 * (q + q1))]
                c = [0.0, *keep, 1.0]
            c = [c[0]] + [b for a, b in zip(c, c[1:]) if b - a > 1e-9]
            c[-1] = 1.0
            for q0, q1 in zip(c, c[1:]):
                out.append(_Seg(s.a + d * q0, s.a + d * q1, s.kind, s.net, s.face))
    return out


def _dist_to_segments(p: np.ndarray, A: np.ndarray, B: np.ndarray) -> np.ndarray:
    d = B - A
    t = np.clip(((p[:, None] - A) * np.conj(d)).real / np.abs(d) ** 2, 0.0, 1.0)
    return np.abs(p[:, None] - (A + d * t))


def _panels(xs: fd.CrossSection, segs: list[_Seg], kappa: float, scale: float,
            centre: Optional[float] = None):
    """Split each segment until every panel is short against its distance
    to the nearest other surface, images in the planes included."""
    A = np.array([s.a for s in segs])
    B = np.array([s.b for s in segs])
    # Corners far from every signal trace carry little and need less.
    sig = np.array([s.kind != "diel" and s.net >= 0 for s in segs])
    away = _dist_to_segments(np.concatenate([A, B]), A[sig], B[sig]).min(axis=1)
    away = np.minimum(away[:len(segs)], away[len(segs):])
    hseg = np.array([H_MIN[s.kind] for s in segs]) * np.maximum(scale, 0.5 * away)
    pa, pb = A.copy(), B.copy()
    own = np.arange(len(segs))
    if centre is not None:
        # Cut what crosses the mirror line, and keep its right-hand half.
        tol = 1e-9 * (np.abs(B - A).max())
        lo, hi = np.minimum(pa.real, pb.real), np.maximum(pa.real, pb.real)
        cross = (lo < centre - tol) & (hi > centre + tol)
        t = np.where(cross, (centre - pa.real) / np.where(cross, (pb - pa).real, 1.0), 0.0)
        at = pa + (pb - pa) * t
        right_b = cross & (pb.real > centre)
        pa = np.where(right_b, at, pa)
        pb = np.where(cross & ~right_b, at, pb)
        keep = hi > centre + tol
        pa, pb, own = pa[keep], pb[keep], own[keep]
    # The outer ends of an interface are where it was cut off, not corners.
    ends = np.concatenate([A.real, B.real])
    far_lo, far_hi = ends.min(), ends.max()
    is_far = lambda q: (np.abs(q.real - far_lo) < 1e-12) | (np.abs(q.real - far_hi) < 1e-12)  # noqa: E731
    diel = np.array([s.kind == "diel" for s in segs])
    corners = np.concatenate([A[~(is_far(A) & diel)], B[~(is_far(B) & diel)]])
    metal_id = np.where(~diel)[0]
    done_a, done_b, done_o = [], [], []
    while len(own):
        mid = 0.5 * (pa + pb)
        ln = np.abs(pb - pa)
        # Copper anywhere near, and every corner. Two dielectric faces close
        # together do not count: their charge varies no faster for it.
        d = _dist_to_segments(mid, A[~diel], B[~diel])
        d[own[:, None] == metal_id] = np.inf
        near = np.minimum(d.min(axis=1), np.abs(mid[:, None] - corners).min(axis=1))
        if xs.ground_bottom is not None:
            near = np.minimum(near, 2 * np.abs(mid.imag - xs.ground_bottom))
        if xs.ground_top is not None:
            near = np.minimum(near, 2 * np.abs(xs.ground_top - mid.imag))
        split = (ln > kappa * near) & (ln > hseg[own])
        done_a.append(pa[~split]); done_b.append(pb[~split]); done_o.append(own[~split])
        pa, pb, own, mid = pa[split], pb[split], own[split], mid[split]
        pa, pb, own = np.concatenate([pa, mid]), np.concatenate([mid, pb]), np.concatenate([own, own])
        if sum(map(len, done_o)) + len(own) > MAX_PANELS:
            raise TooManyPanels("the cross-section needs more boundary panels than this solver "
                                "takes on; check the dimensions (copper much thinner than "
                                "1/200 of its width is better given as zero thickness)")
    return np.concatenate(done_a), np.concatenate(done_b), np.concatenate(done_o)


# -------------------------------------------------------------- kernels

def _ends(a: np.ndarray, b: np.ndarray):
    """The distinct end points of the panels, and each panel's two."""
    v, idx = np.unique(np.concatenate([a, b]), return_inverse=True)
    return v, idx[:len(a)], idx[len(a):]


def _log_int(z, a, b, want_phi=True, want_field=True):
    """The integral of ln|z - z'| over each panel a-b, and the complex
    derivative of the integral of ln(z - z').

    Neighbouring panels share an end point, so the logarithm and the
    angle are taken once per point. Only the angle a panel subtends
    enters, which is why the branch of the logarithm does not matter.
    """
    v, ia, ib = _ends(a, b)
    dx = z.real[:, None] - v.real
    dy = z.imag[:, None] - v.imag
    r2 = dx * dx + dy * dy
    lg = 0.5 * np.log(np.where(r2 == 0.0, 1.0, r2))
    th = np.arctan2(dy, dx)
    ln = np.abs(b - a)
    cx, cy = (b - a).real / ln, (b - a).imag / ln
    la, lb = lg[:, ia], lg[:, ib]
    al = th[:, ia] - th[:, ib]
    al -= 2.0 * math.pi * np.round(al / (2.0 * math.pi))
    # Coordinates along and across the panel, from its start.
    xa = dx[:, ia] * cx + dy[:, ia] * cy
    ya = dy[:, ia] * cx - dx[:, ia] * cy
    # A point on the panel itself sees it under pi or -pi, by rounding; the
    # principal value is 0. No other surface comes this close to a panel.
    al = np.where(np.abs(ya) <= 1e-6 * ln, 0.0, al)
    phi = xa * la - (xa - ln) * lb - ya * al - ln if want_phi else None
    dphi = ((la - lb) + 1j * al) * (cx - 1j * cy) if want_field else None
    return phi, dphi


_GX, _GW = np.polynomial.legendre.leggauss(4)


def _lnsinh(u):
    """ln|sinh u| without overflow, and coth u."""
    s = np.where(u.real >= 0, 1.0, -1.0)
    us = u * s
    e = np.exp(-2.0 * us)
    return us.real + np.log(np.abs(1.0 - e)) - math.log(2.0), s * (1.0 + e) / (1.0 - e)


def _influence(xs: fd.CrossSection, z: np.ndarray, a: np.ndarray, b: np.ndarray,
               want_phi: bool = True, want_field: bool = True):
    """Potential and complex field (Ex - jEy) at ``z`` per unit charge
    density over 2 pi eps0 on each panel, with the planes' images."""
    lo, hi = xs.ground_bottom, xs.ground_top
    phi = np.zeros((len(z), len(a))) if want_phi else None
    dphi = np.zeros((len(z), len(a)), dtype=complex) if want_field else None

    def add(sa, sb, sign):
        p, dp = _log_int(z, sa, sb, want_phi, want_field)
        if want_phi:
            np.add(phi, sign * p, out=phi)
        if want_field:
            np.add(dphi, sign * dp, out=dphi)

    add(a, b, -1.0)
    # One image in each plane, in closed form.
    for y in (lo, hi):
        if y is not None:
            add(np.conj(a) + 2j * y, np.conj(b) + 2j * y, 1.0)
    if lo is not None and hi is not None:
        # The rest of the image series is smooth: quadrature over the panel.
        k = math.pi / (2.0 * (hi - lo))
        half = 0.5 * np.abs(b - a)
        lnk = math.log(k)
        for g, w in zip(_GX, _GW):
            zs = 0.5 * (a + b) + 0.5 * (b - a) * g
            u = z[:, None] - zs
            v = z[:, None] - (np.conj(zs) + 2j * lo)
            t = z[:, None] - (np.conj(zs) + 2j * hi)
            su, cu = _lnsinh(k * u)
            sv, cv = _lnsinh(k * v)
            if want_phi:
                r = -(su - np.log(np.abs(u)) - lnk) + (
                    sv - np.log(np.abs(v)) - np.log(np.abs(t)) - lnk)
                phi += r * (half * w)
            if want_field:
                dr = -(k * cu - 1.0 / u) + (k * cv - 1.0 / v - 1.0 / t)
                dphi += dr * (half * w)
    return phi, None if dphi is None else -dphi


# ---------------------------------------------------------------- solve

def _mirror(xs: fd.CrossSection) -> Optional[tuple[float, dict[int, int]]]:
    """The centre line and the conductor pairing of a symmetric section."""
    sig = [m for m in xs.metals if m.net >= 0]
    c = 0.5 * (min(m.x0 for m in sig) + max(m.x1 for m in sig))
    tol = 1e-9 * (max(m.x1 for m in sig) - min(m.x0 for m in sig))
    pairs: dict[int, int] = {}
    for m in xs.metals:
        t0, t1 = m.top()
        want = (2 * c - m.x1, 2 * c - m.x0, m.y0, m.y1, 2 * c - t1, 2 * c - t0)
        for q in xs.metals:
            have = (q.x0, q.x1, q.y0, q.y1, *q.top())
            if (q.net >= 0) == (m.net >= 0) and all(abs(i - j) <= tol for i, j in zip(want, have)):
                if pairs.setdefault(m.net, q.net) != q.net:
                    return None
                break
        else:
            return None
    return c, pairs


def _solve_once(xs: fd.CrossSection, eps: Sequence[complex], kappa: float,
                loss: bool = True, halve: bool = False) -> BemSolution:
    feat = [m.x1 - m.x0 for m in xs.metals if m.net >= 0]
    feat += [m.y1 - m.y0 for m in xs.metals if m.y1 > m.y0]
    scale = min(f for f in feat if f > 0)
    segs = _segments(xs)
    mirror = _mirror(xs)
    a, b, own = _panels(xs, segs, kappa, scale, mirror[0] if mirror else None)
    if halve:
        # Every panel in two, so the second solve refines the first one
        # uniformly and the error falls by a known ratio.
        mid = 0.5 * (a + b)
        a, b, own = np.concatenate([a, mid]), np.concatenate([mid, b]), np.concatenate([own, own])
    n = len(a)
    ln = np.abs(b - a)
    mid = 0.5 * (a + b)
    kind = np.array([segs[o].kind for o in own])
    net = np.array([segs[o].net for o in own])
    face = np.array([segs[o].face for o in own])
    nrm = -1j * (b - a) / ln                       # right of a -> b: outward on metal
    off = 1e-6 * scale
    e_plus = _eps_at(xs, mid.real + off * nrm.real, mid.imag + off * nrm.imag, eps)
    e_minus = _eps_at(xs, mid.real - off * nrm.real, mid.imag - off * nrm.imag, eps)
    metal = kind != "diel"
    im = np.where(metal)[0]                        # potential rows
    ie = np.where(kind != "metal")[0]              # rows that need the normal field
    il = np.where(~metal)[0]                       # interface rows
    le = kind[ie] == "diel"
    nets = sorted({m.net for m in xs.metals if m.net >= 0})
    open_ref = xs.ground_bottom is None and xs.ground_top is None

    # A symmetric section is solved on one half, once with the other half
    # charged alike and once opposite: an eighth of the work each.
    sources = [(a, b)]
    if mirror:
        c = 2.0 * mirror[0]
        sources.append((c - np.conj(a), c - np.conj(b)))
    P, N = [], []
    for sa, sb in sources:
        P.append(_influence(xs, mid[im], sa, sb, want_field=False)[0])
        N.append((_influence(xs, mid[ie], sa, sb, want_phi=False)[1] * nrm[ie, None]).real
                 if len(ie) else np.zeros((0, n)))
    partner = mirror[1] if mirror else {}

    def drive(k: int, sign: int) -> np.ndarray:
        on = (net == k).astype(float)
        return on if not mirror else 0.5 * (on + sign * (net == partner[k]))

    signs = (1, -1) if mirror else (1,)
    if mirror and all(partner[k] == k for k in nets):
        signs = (1,)                               # one centred line has no odd part

    def run(vacuum: bool):
        sig = []
        for sg in signs:
            p = P[0] + sg * P[1] if mirror else P[0]
            if vacuum:
                rows, m_ = im, len(im)
                A = p[:, im] / scale
                rhs = np.stack([drive(k, sg)[im] for k in nets], axis=1) / scale
            else:
                nf = N[0] + sg * N[1] if mirror else N[0]
                rows, m_ = np.arange(n), n
                A = np.zeros((n, n), dtype=complex)
                A[im] = p / scale
                # (e+ - e-) En_pv + (e+ + e-) sigma / 2 = 0, in units of 2 pi eps0.
                A[il] = (e_plus - e_minus)[il, None] * nf[le]
                A[il, il] += (e_plus + e_minus)[il] * math.pi
                rhs = np.zeros((n, len(nets)), dtype=complex)
                rhs[im] = np.stack([drive(k, sg)[im] for k in nets], axis=1) / scale
            if open_ref and sg > 0:
                # No plane: the potential floats, and the total charge is zero.
                A = np.pad(A, ((0, 1), (0, 1)))
                A[:m_, m_] = metal[rows]
                A[m_, :m_] = ln[rows]
                rhs = np.vstack([rhs, np.zeros((1, len(nets)))])
            x = lu_solve(lu_factor(A, overwrite_a=True, check_finite=False), rhs,
                         check_finite=False)[:m_]
            full = np.zeros((n, len(nets)), dtype=x.dtype)
            full[rows] = x
            sig.append(full)
        right = sum(sig)
        left = sum(sg * q for sg, q in zip(signs, sig)) if mirror else None
        return right, left

    def charge(s, other, ep, em):
        """Free charge density of each panel, over eps0."""
        q = 2.0 * math.pi * ep[:, None] * s        # no field inside solid copper
        sh = np.where(kind == "sheet")[0]
        if len(sh):
            r = np.searchsorted(ie, sh)
            en = N[0][r] @ s + (N[1][r] @ other if mirror else 0.0)
            q[sh] = (ep[sh, None] * (en + math.pi * s[sh]) - em[sh, None] * (en - math.pi * s[sh]))
        return q

    def matrix(right, left, ep, em):
        qr = charge(right, left, ep, em) * ln[:, None]
        C = np.array([np.sum(qr[net == i], axis=0) if np.any(net == i)
                      else np.zeros(len(nets), dtype=qr.dtype) for i in nets])
        if mirror:
            ql = charge(left, right, ep, em) * ln[:, None]
            for r, i in enumerate(nets):
                sel = metal & (net == partner[i])
                if np.any(sel):
                    C[r] = C[r] + np.sum(ql[sel], axis=0)
        return 0.5 * (C + C.T) * EPS0

    Cd = matrix(*run(False), e_plus, e_minus)
    one = np.ones(n)
    vr, vl = run(True)
    Cv = matrix(vr, vl, one, one).real

    j2: dict[str, np.ndarray] = {}
    if loss and not np.any(kind == "sheet"):
        halves = [vr] + ([vl] if mirror else [])
        for f in ("bottom", "side", "top"):
            sel = face == f
            W = np.zeros((len(nets), len(nets)))
            for h in halves:
                j = 2.0 * math.pi * h[sel] * EPS0 * C0   # A/m for 1 V, TEM in vacuum
                W += (j * ln[sel, None]).T @ j
            j2[f] = W
        W = np.zeros((len(nets), len(nets)))
        sa = np.concatenate([q[0][im] for q in sources])
        sb = np.concatenate([q[1][im] for q in sources])
        sv = np.concatenate([h[im] for h in halves])
        for y in (xs.ground_bottom, xs.ground_top):
            if y is not None:
                W += _plane_j2(xs, y, sa, sb, sv)
        j2["plane"] = W
    return BemSolution(C=Cd.real, C0=Cv, G=-Cd.imag, L=MU0 * EPS0 * np.linalg.inv(Cv), j2=j2,
                       nodes=n * len(sources), nets=nets, xs=xs, open_ref=open_ref)


def _plane_j2(xs, y, a, b, sv):
    """Integral of J_i J_j along a reference plane."""
    xl, xr = a.real.min(), a.real.max()
    xl, xr = min(xl, b.real.min()), max(xr, b.real.max())
    gap = max(min(np.abs(a.imag - y).min(), np.abs(b.imag - y).min()), 1e-9)
    total = xr - xl
    # Uniform under the copper, geometric outside; far tails fall as x^-4.
    core = np.linspace(xl - 4 * gap, xr + 4 * gap, int(min(max((total + 8 * gap) / (0.1 * gap), 200), 3000)))
    tail = 4 * gap + (np.geomspace(1.0, 1.0 + 200.0 * (total + gap) / gap, 200) - 1.0) * gap
    x = np.concatenate([(xl - tail)[::-1][:-1], core, (xr + tail)[1:]])
    z = x + 1j * y
    _, fld = _influence(xs, z, a, b, want_phi=False)
    j = (-(fld.imag) @ sv) * EPS0 * C0
    w = np.gradient(x)
    return (j * w[:, None]).T @ j


def solve(xs: fd.CrossSection, eps: Optional[Sequence[complex]] = None, *,
          kappa: float = KAPPA, refine: bool = True, loss: bool = True) -> BemSolution:
    """Solve the section on two panel sets and extrapolate.

    ``eps`` overrides the complex relative permittivity of each slab and
    then each coating; by default it is ``er (1 - j tand)`` of each.
    ``refine=False`` stops at the first set, for a width search.
    """
    if eps is None:
        eps = ([d.er * (1 - 1j * d.tand) for d in xs.dielectrics]
               + [c.er * (1 - 1j * c.tand) for c in xs.coatings])
    from ...si._threads import single_blas_thread
    with single_blas_thread():
        return _solve(xs, eps, kappa, refine, loss)


def _solve(xs, eps, kappa, refine, loss) -> BemSolution:
    s1 = _solve_once(xs, eps, kappa, loss)
    if not refine:
        return s1
    s2 = _solve_once(xs, eps, kappa, loss, halve=True)
    k = 1.0 / 3.0                                   # second order in panel length
    c_raw = s2.C.copy()
    s2.C = s2.C + (s2.C - s1.C) * k
    s2.C0 = s2.C0 + (s2.C0 - s1.C0) * k
    s2.G = s2.G + (s2.G - s1.G) * k
    s2.L = MU0 * EPS0 * np.linalg.inv(s2.C0)
    s2.j2 = {f: s2.j2[f] + (s2.j2[f] - s1.j2[f]) * k for f in s2.j2}
    s2.extrapolation = float(np.max(np.abs(np.diag(s2.C - c_raw) / np.diag(s2.C))))
    return s2


def series_impedance(sol: BemSolution, v: Sequence[float], zs: dict[str, complex]) -> complex:
    """Surface-impedance part of the series impedance (ohm/m per line).

    ``v`` is the drive pattern and ``zs`` the surface impedance of each
    face. The real part is the AC resistance; the imaginary part over w
    is the internal inductance.
    """
    v = np.asarray(v, dtype=float)
    n = float(v @ v)
    i = C0 * (sol.C0 @ v)                           # vacuum TEM line currents
    # Power sum over the lines a mode drives, per line, per unit current.
    p = sum(zs[f] * float(v @ sol.j2[f] @ v) for f in sol.j2)
    i_line = float(v @ i) / n
    return p / (n * i_line * i_line)
