# SPDX-License-Identifier: Apache-2.0
"""Finishes, roughness and what they do to a line."""
from __future__ import annotations

import cmath
import math

import pytest

from eda_agent.engineering import toolkit
from eda_agent.engineering.toolkit import surface, tline


def _out(name, inputs):
    r = toolkit.run(name, inputs)
    assert r["ok"], r
    return {o["key"]: o["value"] for o in r["outputs"]}, r


def test_plain_copper_is_the_textbook_surface_resistance():
    z = surface.layered(5e9, ())
    assert z.real == pytest.approx(tline.surface_resistance(5e9), rel=1e-12)
    assert z.imag == pytest.approx(z.real, rel=1e-12)


def test_thin_copper_levels_off_at_its_dc_resistance():
    half = 17.5e-6
    assert surface.layered(1e3, (), half_thickness=half).real == pytest.approx(
        tline.RHO_CU / half, rel=1e-3)


def test_a_plated_layer_goes_from_invisible_to_all_there_is():
    f, ni = 5e9, surface.Metal(1.0e-7)
    eta = cmath.sqrt(2j * math.pi * f * surface.MU0 * 1.0e-7)
    assert surface.layered(f, [(ni, 1e-12)]) == pytest.approx(surface.layered(f, ()), rel=1e-3)
    assert surface.layered(f, [(ni, 1e-3)]) == pytest.approx(eta, rel=1e-9)


def test_nickel_resonates_where_it_was_measured():
    ni = surface.NICKEL
    assert ni.mu(1e6).real == pytest.approx(6.0, rel=1e-3)
    assert ni.mu(1e12).real == pytest.approx(2.0, rel=1e-3)
    peak = max(range(5, 100), key=lambda k: -ni.mu(k * 1e8).imag)
    assert peak * 1e8 == pytest.approx(2.6e9, rel=0.08)
    assert all(ni.mu(k * 1e8).imag <= 0 for k in range(1, 400))      # passive


def test_the_causal_huray_factor_is_hurays_on_the_resistance():
    for f in (1e8, 1e9, 2e10):
        z = (1 + 1j) * surface.rough(f, "huray", radius=0.5e-6, sr=1.8)
        assert z.real == pytest.approx(tline.rough_huray(f, 0.5e-6, 1.8), rel=1e-12)
        assert z.imag > z.real


def test_cannonball_and_modified_hammerstad():
    r, sr = surface.cannonball(3.175e-6)
    assert r == pytest.approx(0.190e-6, rel=0.01)                    # Polar AP8195's example
    top = surface.rough(1e13, "cannonball", rz=3.0e-6)
    assert top.real == pytest.approx(1 + 1.5 * sr, rel=0.1)
    f = 1e10
    assert surface.rough(f, "modified_hammerstad", rq=1e-6, rf=2.0).real == pytest.approx(
        tline.rough_hammerstad(f, 1e-6))
    assert surface.rough(1e13, "modified_hammerstad", rq=1e-6, rf=5.0).real == pytest.approx(5, rel=0.01)


def test_enig_costs_loss_on_bare_copper_and_nothing_under_mask():
    at = {"frequency": "10 GHz"}
    bare, _ = _out("microstrip", at)
    enig, _ = _out("microstrip", dict(at, finish="enig"))
    assert 1.4 < enig["loss_conductor"] / bare["loss_conductor"] < 2.6
    masked, _ = _out("microstrip", dict(at, mask_t="0.6 mil"))
    both, r = _out("microstrip", dict(at, mask_t="0.6 mil", finish="enig"))
    assert both["loss_conductor"] == masked["loss_conductor"]
    assert any("finish is left out" in w for w in r["warnings"])


def test_only_the_outer_faces_carry_the_finish():
    f, lay = 5e9, surface.finish_layers("enig")
    z = surface.faces(f, {}, 35e-6, lay)
    assert z["bottom"] == surface.faces(f, {}, 35e-6)["bottom"]
    assert z["top"] == z["side"] != z["bottom"]


def test_mask_and_silkscreen_each_lower_the_impedance():
    base = {"frequency": 0}
    steps = [{}, {"mask_t": "0.5 mil"}, {"mask_t": "1 mil", "mask_over": "0.5 mil"},
             {"mask_t": "1 mil"}, {"mask_t": "1 mil", "silk_t": "0.8 mil"}]
    z = [_out("microstrip", dict(base, **s))[0]["z0"] for s in steps]
    assert z == sorted(z, reverse=True) and z[0] - z[-1] > 2


def test_mask_pooled_in_the_gap_lowers_the_pair():
    base = {"frequency": 0, "mask_t": "0.6 mil", "s": "4 mil"}
    a = _out("edge_coupled_microstrip", base)[0]
    b = _out("edge_coupled_microstrip", dict(base, mask_gap="1.6 mil"))[0]
    assert 0.5 < a["zdiff"] - b["zdiff"] < 5
    assert abs(a["zeven"] - b["zeven"]) < 0.3 * (a["zdiff"] - b["zdiff"])


def test_resin_between_the_traces_raises_the_stripline_pair():
    a = _out("edge_coupled_stripline", {"frequency": 0})[0]
    b = _out("edge_coupled_stripline", {"frequency": 0, "er_res": 3.2})[0]
    assert b["zdiff"] > a["zdiff"] + 1


def test_the_full_impedance_is_above_the_lossless_one_and_closes_in():
    low = _out("microstrip", {"frequency": "200 MHz"})[0]
    high = _out("microstrip", {"frequency": "20 GHz", "roughness": "none"})[0]
    assert low["z0_ac"] / low["z0"] - 1 > 4 * (high["z0_ac"] / high["z0"] - 1) > 0


def test_verify_runs_the_second_solver():
    for name in ("microstrip", "edge_coupled_stripline"):
        _, r = _out(name, {"method": "verify"})
        mine = [c for c in r["cross_checks"] if "Finite-difference" in c["model"]]
        assert len(mine) == 1 and abs(mine[0]["difference_percent"]) < 0.3
