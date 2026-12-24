# SPDX-License-Identifier: Apache-2.0
"""The full-wave dispersion of microstrip lines and pairs, against what
does not depend on it: a published dispersion model, the static
spectral-domain solve, and lines that must not disperse at all."""
from __future__ import annotations

import math

import pytest

import spectral_reference as ref
from eda_agent.engineering import toolkit
from eda_agent.engineering.toolkit import fullwave, tline
from eda_agent.engineering.toolkit.core import MIL


def _static(w, below, above=(), s=0.0, odd=False):
    line = fullwave._Line(w * MIL, s * MIL, tuple((d * MIL, e) for d, e in below),
                          tuple((d * MIL, e) for d, e in above), False, odd)
    return line.mode(0.0, 3.0)[0]


def _disp(w, f, below, above=(), **kw):
    if "s" in kw:
        kw["s"] *= MIL
    return fullwave.dispersion(w * MIL, f, [(d * MIL, e) for d, e in below],
                               [(d * MIL, e) for d, e in above], **kw)


@pytest.mark.parametrize("w,h,er,top", [
    (6, 4, 4.2, 60e9), (14, 7, 4.2, 60e9), (20, 10, 3.5, 60e9), (24, 25, 9.8, 30e9)])
def test_a_single_line_follows_kirschning_and_jansen(w, h, er, top):
    """Their fit is stated to 0.6 % of full-wave results."""
    ee = tline.microstrip_hj(w * MIL, h * MIL, 0.0, er)[1]
    for f in (1e9, 10e9, top):
        kj = tline.microstrip_dispersion(ee, er, w * MIL, h * MIL, f) / ee
        assert _disp(w, f, [(h, er)])[0] == pytest.approx(kj, rel=4e-3)
    assert _disp(w, top, [(h, er)])[0] > 1.02


@pytest.mark.parametrize("above", [(), ((1.0, 3.5),), ((0.8, 3.5), (0.8, 3.0))])
def test_at_dc_a_pair_is_the_static_solve(above):
    """The integral is cut off without a tail correction here: it cancels in
    the ratio the module gives, and shows as 0.02 % in Er_eff itself."""
    w, s = 5.0, 5.0
    strips = [(-(w + s) / 2 * MIL, w * MIL), ((w + s) / 2 * MIL, w * MIL)]
    c = ref.capacitance(strips, [(4 * MIL, 4.2)], [(d * MIL, e) for d, e in above] or [(MIL, 1.0)])
    c0 = ref.capacitance(strips, [(4 * MIL, 1.0)], [(MIL, 1.0)])
    odd = (c[0, 0] - c[0, 1]) / (c0[0, 0] - c0[0, 1])
    even = (c[0, 0] + c[0, 1]) / (c0[0, 0] + c0[0, 1])
    assert _static(w, [(4, 4.2)], above, s, True) == pytest.approx(odd, rel=3e-4)
    assert _static(w, [(4, 4.2)], above, s, False) == pytest.approx(even, rel=3e-4)


@pytest.mark.parametrize("kw", [{}, {"s": 5}, {"s": 5, "odd": True}])
def test_a_line_in_one_dielectric_between_planes_never_disperses(kw):
    e, z = _disp(6, 30e9, [(5, 4.0)], [(7, 4.0)], top_ground=True, **kw)
    assert e == pytest.approx(1.0, abs=1e-6) and z == pytest.approx(1.0, abs=1e-6)


def test_far_apart_both_modes_are_the_single_line():
    one = _disp(6, 30e9, [(4, 4.2)], [(1, 3.5)])
    for odd in (False, True):
        assert _disp(6, 30e9, [(4, 4.2)], [(1, 3.5)], s=640, odd=odd) == pytest.approx(one, rel=1e-4)


def test_more_terms_and_a_longer_integral_change_nothing(monkeypatch):
    args = (5, 30e9, [(4, 4.2)], [(1, 3.5)])
    got = [_disp(*args, s=5, odd=o) for o in (False, True)]
    monkeypatch.setattr(fullwave, "TERMS", 9)
    monkeypatch.setattr(fullwave, "_REACH", 150.0)
    fullwave._ratios.cache_clear()
    fine = [_disp(*args, s=5, odd=o) for o in (False, True)]
    fullwave._ratios.cache_clear()
    for a, b in zip(got, fine):
        assert a == pytest.approx(b, rel=1e-5)


def test_the_pair_calculator_carries_it():
    base = {"f_spec": 0, "tand": 0, "roughness": "none", "mask_t": "1 mil"}
    lo = toolkit.run("edge_coupled_microstrip", {**base, "frequency": "1 MHz"})
    hi = toolkit.run("edge_coupled_microstrip", {**base, "frequency": "30 GHz"})
    v = [{o["key"]: o["value"] for o in r["outputs"]} for r in (lo, hi)]
    for key in ("er_eff_odd", "er_eff_even"):
        assert v[1][key] > v[0][key]
    # The even mode has more field in the air, so it moves more: the two
    # modes drift apart, which is skew and mode conversion on a real pair.
    assert v[1]["er_eff_even"] / v[0]["er_eff_even"] > v[1]["er_eff_odd"] / v[0]["er_eff_odd"]
    assert v[1]["zdiff_static"] == pytest.approx(v[0]["zdiff"], rel=1e-6)
    assert "full-wave" in hi["model"]


def test_a_surface_wave_is_reported():
    got = toolkit.run("microstrip", {"h": "25 mil", "w": "24 mil", "er": 9.8, "frequency": "60 GHz"})
    assert any("surface wave" in w for w in got["warnings"])
    assert not math.isnan(got["outputs"][0]["value"])
