# SPDX-License-Identifier: Apache-2.0
"""The layout-side entry to the solver."""
from __future__ import annotations

import pytest

from eda_agent.engineering import toolkit
from eda_agent.engineering.toolkit import line


@pytest.mark.parametrize("layer,target,gap", [
    (line.Line("microstrip", 4, 4.2), 50, None), (line.Line("microstrip", 4, 4.2), 90, 6.0),
    (line.Line("microstrip", 12.6, 4.8, 1.417, mask=0), 50, None),
    (line.Line("stripline", 5, 4.2, 0.689, 8, 3.9), 50, None),
    (line.Line("stripline", 5, 4.2, 0.689, 8, 3.9, etch=0.4), 100, 5.0)])
def test_the_width_found_gives_the_target(layer, target, gap):
    w = line.width_for(layer, target, gap)
    got = line.impedance(layer, w, gap)
    assert got["zdiff" if gap else "z0"] == pytest.approx(target, rel=1e-4)


def test_it_is_the_calculators_own_number():
    r = toolkit.run("edge_coupled_microstrip", {
        "w": "5 mil", "s": "6 mil", "h": "4 mil", "t": "1.4 mil", "er": 4.2, "frequency": 0,
        "mask_t": "0.6 mil"})
    want = next(o["value"] for o in r["outputs"] if o["key"] == "zdiff")
    got = line.impedance(line.Line("microstrip", 4, 4.2, 1.4), 5, 6)
    assert got["zdiff"] == pytest.approx(want, rel=2e-5)


def test_a_target_out_of_reach_is_none():
    layer = line.Line("microstrip", 4, 4.2)
    assert line.width_for(layer, 300) is None
    assert line.width_for(layer, 1.0) is None


def test_nonsense_is_refused():
    with pytest.raises(ValueError):
        line.Line("coax", 4, 4.2)
    with pytest.raises(ValueError):
        line.Line("microstrip", 0, 4.2)
    with pytest.raises(ValueError):
        line.impedance(line.Line("microstrip", 4, 4.2), 5, 0)
    with pytest.raises(ValueError):
        line.width_for(line.Line("microstrip", 4, 4.2), 0)
