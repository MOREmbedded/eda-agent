# SPDX-License-Identifier: Apache-2.0
"""The boundary-element solver against exact results and other methods.

Three kinds of reference, none sharing its method: exact conformal maps,
the spectral-domain solution of flat strips in layers (spectral_reference),
and the finite-difference solver for the sections only a numerical method
can do. Published figures for two real stackups come from a comparison of
commercial solvers posted to the si-list.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from eda_agent.engineering import toolkit
from eda_agent.engineering.toolkit import bem, impedance, tline
from eda_agent.engineering.toolkit import fdsolver as fd

import spectral_reference as spectral

MIL = 25.4e-6
UM = 1e-6


def _zs(sol):
    """(Z0,) of one line, or (Zdiff, Zcommon) of a pair."""
    C, V, c = sol.C, sol.C0, fd.C0
    if len(C) == 1:
        return (1 / (c * math.sqrt(C[0, 0] * V[0, 0])),)
    odd = 1 / (c * math.sqrt((C[0, 0] - C[0, 1]) * (V[0, 0] - V[0, 1])))
    even = 1 / (c * math.sqrt((C[0, 0] + C[0, 1]) * (V[0, 0] + V[0, 1])))
    return 2 * odd, even / 2


def _pair(w, top, s, y, t):
    return [fd.Metal(x - w / 2, x + w / 2, y, y + t, i, x - top / 2, x + top / 2)
            for i, x in enumerate((-(s + w) / 2, (s + w) / 2))]


# ---- exact -------------------------------------------------------------------

@pytest.mark.parametrize("u", [0.1, 0.5611, 2.0])
def test_stripline_is_cohns_closely(u):
    b, w = 1e-3, u * 1e-3
    xs = fd.CrossSection([fd.Metal(-w / 2, w / 2, b / 2, b / 2, 0)], [fd.Dielectric(0, b, 4.2)],
                         ground_bottom=0.0, ground_top=b)
    assert _zs(bem.solve(xs))[0] == pytest.approx(tline.stripline_cohn(w, b, 4.2), rel=5e-5)


@pytest.mark.parametrize("w,s", [(0.3, 0.1), (0.2, 0.6), (0.5, 0.02)])
def test_coupled_stripline_is_cohns_closely(w, s):
    b = 1e-3
    xs = fd.CrossSection(_pair(w * b, w * b, s * b, b / 2, 0.0), [fd.Dielectric(0, b, 3.5)],
                         ground_bottom=0.0, ground_top=b)
    zdiff, zcom = _zs(bem.solve(xs))
    ze, zo = tline.coupled_stripline_cohn(w * b, s * b, b, 3.5)
    assert zdiff == pytest.approx(2 * zo, rel=2e-4)
    assert zcom == pytest.approx(ze / 2, rel=2e-4)


def test_microstrip_in_air_is_hammerstad_jensens():
    # Their fit to the exact map: 0.01 % up to w/h = 1, 0.03 % beyond.
    for u in (0.2, 1.0, 5.0):
        h = 0.2e-3
        xs = fd.CrossSection([fd.Metal(-u * h / 2, u * h / 2, h, h, 0)],
                             [fd.Dielectric(0, h, 1.0)], ground_bottom=0.0)
        assert _zs(bem.solve(xs))[0] == pytest.approx(tline.microstrip_hj(u * h, h, 0, 1.0)[0],
                                                      rel=1e-4)


def test_square_coax_thick_copper_with_four_square_corners():
    """A square bar in a square tube twice its size: C = 10.2341 eps0."""
    u, g = 1e-3, 1e-5
    ms = [fd.Metal(-u / 2, u / 2, u / 2, 1.5 * u, 0),
          fd.Metal(-2 * u, -u, g, 2 * u - g, -1), fd.Metal(u, 2 * u, g, 2 * u - g, -1)]
    xs = fd.CrossSection(ms, [fd.Dielectric(0, 2 * u, 1.0)], ground_bottom=0.0, ground_top=2 * u)
    assert bem.solve(xs).C0[0, 0] / fd.EPS0 == pytest.approx(10.2341, rel=1e-4)


# ---- layers: the spectral-domain method ----------------------------------------

def test_the_spectral_reference_is_itself_exact():
    b = 1e-3
    c = spectral.capacitance([(0, b / 2)], [(b / 2, 4.2)], [(b / 2, 4.2)], True)[0, 0]
    assert math.sqrt(4.2) / fd.C0 / c == pytest.approx(tline.stripline_cohn(b / 2, b, 4.2), rel=2e-6)


@pytest.mark.parametrize("strips,below,above,top", [
    ([(0, 6)], [(4, 4.2)], [(1, 1.0)], False),                        # bare
    ([(0, 6)], [(4, 4.2)], [(1, 3.5)], False),                        # solder mask
    ([(0, 6)], [(4, 4.2)], [(0.6, 3.5), (0.8, 5.0)], False),          # mask and silkscreen
    ([(-5, 5), (5, 5)], [(4, 4.2)], [(0.6, 3.5), (0.8, 5.0)], False),
    ([(-5, 5), (4, 3)], [(5, 4.2)], [(8, 3.2)], True),                # core and prepreg
])
def test_mask_and_silkscreen_match_the_spectral_domain_solution(strips, below, above, top):
    h = sum(d for d, _ in below)
    diel, y = [fd.Dielectric(0, h * MIL, below[0][1])], h
    for d, e in above:
        diel.append(fd.Dielectric(y * MIL, (y + d) * MIL, e))
        y += d
    xs = fd.CrossSection([fd.Metal((c - w / 2) * MIL, (c + w / 2) * MIL, h * MIL, h * MIL, i)
                          for i, (c, w) in enumerate(strips)], diel, ground_bottom=0.0,
                         ground_top=y * MIL if top else None)
    m = [[(p * MIL, q) for p, q in part] for part in (below, above)]
    ref = spectral.capacitance([(c * MIL, w * MIL) for c, w in strips], m[0], m[1], top)
    assert np.allclose(np.diag(bem.solve(xs).C), np.diag(ref), rtol=1.5e-4, atol=0)


# ---- real sections: the grid solver, and other people's solvers ------------------

def _masked_pair(etch=1.0):
    return impedance._coat(
        fd.CrossSection(_pair(5 * MIL, (5 - etch) * MIL, 4 * MIL, 4 * MIL, 1.6 * MIL),
                        [fd.Dielectric(0, 4 * MIL, 4.2, 0.02)], ground_bottom=0.0,
                        feature=4 * MIL),
        {"mask_t": 1 * MIL, "mask_over": 0.5 * MIL, "mask_gap": 1.4 * MIL, "mask_er": 3.5,
         "mask_tand": 0.03, "silk_t": 0.8 * MIL, "silk_er": 4.5}, 4 * MIL)


@pytest.mark.parametrize("etch,close", [(0.0, 5e-4), (1.0, 3e-3)])
def test_a_full_outer_layer_section_agrees_with_the_grid_solver(etch, close):
    """Trapezoids are staircases on the grid, which is where the larger
    difference comes from: it shrinks as the grid is refined."""
    xs = _masked_pair(etch)
    a, b = bem.solve(xs), impedance._solve_fd(xs)
    assert _zs(a) == pytest.approx(_zs(b), rel=close)
    assert a.G[0, 0] == pytest.approx(b.G[0, 0], rel=5e-3)


@pytest.mark.parametrize("name,low,high", [
    ("stripline", 99.8, 101.2), ("microstrip", 105.2, 107.3)])
def test_two_real_stackups_land_among_the_commercial_solvers(name, low, high):
    """si-list, "2D Field Solver Comparisons" (2018). Zdiff there:
    stripline: Simbeor SFS 100.8, Si9000 100.6, HyperLynx 100.1;
    masked microstrip: Simbeor SFS 105.2, Si9000 107.3, HyperLynx 106.3.
    The post leaves open whether the 160 um prepreg includes the copper;
    both readings are checked."""
    if name == "stripline":
        got = []
        for top in (285.0, 285.0 + 13.399):
            xs = fd.CrossSection(_pair(101 * UM, 88.3 * UM, 149 * UM, 125 * UM, 13.399 * UM),
                                 [fd.Dielectric(0, 125 * UM, 4.1),
                                  fd.Dielectric(125 * UM, top * UM, 3.9)],
                                 ground_bottom=0.0, ground_top=top * UM)
            got.append(_zs(bem.solve(xs))[0])
    else:
        h = 260 * UM
        got = [_zs(bem.solve(fd.CrossSection(
            _pair(180 * UM, 154.6 * UM, 150 * UM, h, 39.408 * UM), [fd.Dielectric(0, h, 4.0)],
            [fd.Conformal(h, 35 * UM, 3.5)], ground_bottom=0.0)))[0]]
    assert all(low <= z <= high for z in got), got


# ---- the solver's own behaviour --------------------------------------------------

def test_a_width_search_sees_a_smooth_curve():
    """Rounding once put panels on the wrong side of their own surface and
    moved Z by 7 % at some widths and not at others."""
    w = 6.0 * np.exp(np.linspace(0, 0.02, 9) + 1e-6 * np.array([3, -1, 4, 1, -5, 9, -2, 6, -5]))
    z = []
    for x in w:
        sec = impedance._coat(fd.CrossSection([impedance._metal(0, x * MIL, 4 * MIL, 1.4 * MIL,
                                                                0.7 * MIL, 0)],
                                              [fd.Dielectric(0, 4 * MIL, 4.2)], ground_bottom=0.0),
                              {"mask_t": 0.6 * MIL, "mask_er": 3.5, "mask_tand": 0.0}, 4 * MIL)
        z.append(_zs(bem.solve(sec, refine=False, loss=False))[0])
    fit = np.polyval(np.polyfit(np.log(w), np.log(z), 2), np.log(w))
    assert np.max(np.abs(np.log(z) - fit)) < 5e-6


def test_the_mirrored_solve_is_the_whole_solve(monkeypatch):
    xs = _masked_pair()
    half = bem.solve(xs)
    monkeypatch.setattr(bem, "_mirror", lambda xs: None)
    whole = bem.solve(xs)
    assert np.allclose(half.C, whole.C, rtol=2e-5) and np.allclose(half.G, whole.G, rtol=5e-5)
    for f in bem.FACES:
        assert np.allclose(half.j2[f], whole.j2[f], rtol=5e-3, atol=1e-3 * whole.j2[f].max())


def test_halving_every_panel_changes_nothing_that_matters():
    xs = _masked_pair()
    assert _zs(bem.solve(xs)) == pytest.approx(_zs(bem.solve(xs, kappa=0.45)), rel=1e-4)


def test_a_uniform_dielectric_gives_exactly_its_er():
    r = toolkit.run("stripline", {"er": 4.2, "tand": 0, "t": "0.7 mil"})
    ee = next(o["value"] for o in r["outputs"] if o["key"] == "er_eff")
    assert ee == pytest.approx(4.2, rel=1e-9)


def test_foil_too_thin_for_panels_falls_back_to_the_grid():
    r = toolkit.run("microstrip", {"w": "500 mil", "h": "0.5 mil", "t": "0.1 mil"})
    assert r["ok"] and "Finite-difference" in r["accuracy"]


def test_resistance_and_inductance_agree_with_the_eddy_current_solver():
    """That solver takes the field inside the copper, not a surface impedance."""
    from eda_agent.engineering.toolkit import surface
    from eda_agent.si import rlgc, section
    from eda_agent.si.materials import Laminate
    sec = section.microstrip(5 * MIL, 4 * MIL, 1.4 * MIL, Laminate(4.2, 0.02), n=2, s=5 * MIL)
    sol = bem.solve(sec.to_fd())
    freqs = [1e8, 1e9, 1e10]
    ref = rlgc.compute(sec, freqs)
    v = np.array([1.0, -1.0])
    for k, f in enumerate(freqs):
        zs = bem.series_impedance(sol, v, surface.faces(f, {}, 1.4 * MIL))
        r = v @ ref.R[k] @ v / 2
        ind = v @ ref.L[k] @ v / 2
        assert zs.real == pytest.approx(r, rel=0.04)
        ext = v @ sol.L @ v / 2
        assert ext + zs.imag / (2 * math.pi * f) == pytest.approx(ind, rel=0.004)
