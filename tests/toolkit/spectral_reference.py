# SPDX-License-Identifier: Apache-2.0
"""A third way to the capacitance of flat strips in layered dielectric.

The spectral-domain (Galerkin) method: the layers are solved exactly in
the Fourier domain by an admittance recursion, and the charge on each
strip is a Chebyshev series over sqrt(1 - x^2), which has the right edge
singularity built in. No panels, no grid, no interface charge. It only
does zero-thickness strips on one interface between uniform layers, and
there it converges to six digits with a few terms, so it is what the
boundary-element solver is held against wherever no exact formula exists:
several dielectrics at once, solder mask and silkscreen over a line.
"""
from __future__ import annotations

import numpy as np
from scipy.special import jv

EPS0 = 8.8541878128e-12


def _admittance(beta, layers, closed):
    """Looking into ``layers`` [(thickness, er), ...] from the strips; behind
    them a ground plane (``closed``) or air to infinity."""
    y = None if closed else np.ones_like(beta)
    for d, er in reversed(layers):
        th = np.tanh(beta * d)
        y = er / th if y is None else er * (y + er * th) / (er + y * th)
    return y


def capacitance(strips, below, above, top_ground=False, terms=8):
    """Maxwell capacitance matrix (F/m). ``strips`` is [(centre, width), ...];
    ``below`` and ``above`` list (thickness, er) going away from them."""
    amin = min(w for _, w in strips) / 2
    span = max(abs(c) + w for c, w in strips)
    # Panels fine enough for the fastest oscillation, far enough for the tail.
    edges = np.concatenate([np.geomspace(1e-7, 1.0, 40) * (np.pi / span) * 0.5,
                            np.arange(1.0, 900.0 * span / amin / np.pi) * (np.pi / span) * 0.5 + 0])
    edges = np.unique(np.concatenate([[1e-12 / span], edges]))
    gx, gw = np.polynomial.legendre.leggauss(6)
    mid, half = (edges[1:] + edges[:-1]) / 2, (edges[1:] - edges[:-1]) / 2
    beta = (mid[:, None] + half[:, None] * gx).ravel()
    wt = (half[:, None] * gw).ravel()
    ytot = _admittance(beta, below, True) + _admittance(beta, above, top_ground)
    green = wt / (np.pi * beta * ytot)
    rows = []
    for c, w in strips:
        a = w / 2
        for n in range(terms):
            rows.append(jv(n, beta * a) * (1j ** n) * np.exp(1j * beta * c))
    F = np.array(rows)
    K = ((F.conj() * green) @ F.T).real
    top = beta[-1]
    einf = below[0][1] + above[0][1]
    # The slow (non-oscillating) tail, each strip with itself.
    for s, (_, w) in enumerate(strips):
        for m in range(terms):
            for n in range(terms):
                if (m + n) % 2 == 0:
                    K[s * terms + m, s * terms + n] += 1.0 / (np.pi ** 2 * einf * (w / 2) * top)
    rhs = np.zeros((len(rows), len(strips)))
    for s in range(len(strips)):
        rhs[s * terms, s] = 1.0
    q = np.linalg.solve(K, rhs)
    return EPS0 * np.array([[q[i * terms, k] for k in range(len(strips))] for i in range(len(strips))])
