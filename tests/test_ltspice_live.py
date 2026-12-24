# SPDX-License-Identifier: Apache-2.0
"""The LTspice tools against the LTspice installed here.

Starts LTspice (hidden), so it is opt-in: set EDA_AGENT_TEST_LTSPICE=1.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

from eda_agent.sim.ngspice import find_ltspice

pytestmark = pytest.mark.skipif(
    os.environ.get("EDA_AGENT_TEST_LTSPICE") != "1" or not find_ltspice(),
    reason="set EDA_AGENT_TEST_LTSPICE=1 on a machine with LTspice")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture
def call(monkeypatch, tmp_path):
    from mcp.server.fastmcp import FastMCP

    from eda_agent.tools.engineering import register_engineering_tools
    monkeypatch.setenv("EDA_AGENT_LTSPICE_RUNS", str(tmp_path / "runs"))
    mcp = FastMCP("t")
    register_engineering_tools(mcp)

    def run(name, **kw):
        out = mcp._tool_manager.get_tool(name).fn(**kw)
        out = asyncio.run(out) if asyncio.iscoroutine(out) else out
        assert out["ok"], out
        return out
    return run


def test_a_drawn_schematic_is_swept_and_measured(call, tmp_path):
    from ltspice_fixtures import ASC
    source = tmp_path / "rc filter.asc"
    source.write_text(ASC, encoding="utf-8")
    run = call("eng_ltspice_run_file", project="live", file=str(source),
               sweep={"rr": [500, "1k", "2k"]}, changes={"C1": "2\u00b5"})
    assert [p.name for p in tmp_path.glob("rc*")] == ["rc filter.asc"]
    assert run["waveforms"]["steps"] == 3, run
    got = call("eng_ltspice_measure", project="live", run_id=run["run_id"], traces=["V(out)"])
    rows = got["results"]["V(out)"]["by_step"]
    theirs = run["measurements"]["vmax"]["values"]
    assert [r["max"] for r in rows] == pytest.approx([t["value"] for t in theirs], rel=1e-4)
    # RC = 1 ms, so 5 ms charges it to 5 (1 - e^-5) V: C1 really is 2 uF.
    assert rows[0]["max"] == pytest.approx(5 * (1 - 2.718281828 ** -5), rel=2e-3)
    assert rows[1]["parameters"] == {"rr": "1000"}
    assert Path(call("eng_ltspice_plot", project="live", run_id=run["run_id"],
                     traces=["V(out)", "I(R1)"])["image"]).is_file()


def test_a_converter_is_stored_whole_and_agrees_with_meas(call):
    from ltspice_fixtures import DECKS
    run = call("eng_ltspice_run", project="live", netlist=DECKS["buck"])
    assert run["waveforms"]["points"] > 10_000, "the waveform was compressed"
    got = call("eng_ltspice_measure", project="live", run_id=run["run_id"], start=150e-6,
               stop=200e-6, traces=["V(out)", "I(L1)", "-V(in)*I(Vin)", "V(out)*I(Rload)"])
    ours, theirs = got["results"], run["measurements"]
    for trace, number, name in (("V(out)", "average", "vavg"), ("V(out)", "peak_to_peak", "vpp"),
                                ("I(L1)", "rms", "irms"), ("-V(in)*I(Vin)", "average", "pin"),
                                ("V(out)*I(Rload)", "average", "pout")):
        assert ours[trace][number] == pytest.approx(theirs[name]["value"], rel=5e-4), name


def test_the_shipped_models_can_be_used(call):
    """A diode from LTspice's own library, in a deck with no title line."""
    run = call("eng_ltspice_run", project="live",
               netlist="V1 in 0 5\nR1 in a 1k\nD1 a 0 1N4148\n.lib standard.dio\n.op\n")
    assert 0.4 < run["waveforms"]["values"]["V(a)"] < 0.8


def test_values_from_a_schematic_mean_the_same_to_ltspice(call):
    from eda_agent.engineering.spice_netlist import build_deck

    def pins(*nets):
        return [{"pin_number": str(n), "net": net} for n, net in enumerate(nets, 1)]
    comps = [{"designator": d, "suggested_prefix": p, "suggested_value": v} for d, p, v in
             (("V1", "V", "5"), ("R1", "R", "1M"), ("R2", "R", "1M5"), ("R3", "R", "4K7"),
              ("R4", "R", "2R2"), ("C1", "C", "100nF 50V X7R"))]
    nets = {"V1": pins("+5V", "GND"), "R1": pins("+5V", "MID"), "R2": pins("MID", "GND"),
            "R3": pins("+5V", "D+"), "R4": pins("D+", "GND"), "C1": pins("D-", "MID")}
    deck = build_deck(comps, nets, analysis="op")
    assert deck.ok, deck.reason
    values = call("eng_ltspice_run", project="live", netlist=deck.deck)["waveforms"]["values"]
    assert values["V(mid)"] == pytest.approx(3.0, rel=1e-4)
    assert values["V(dp)"] == pytest.approx(5 * 2.2 / 4702.2, rel=1e-4)
