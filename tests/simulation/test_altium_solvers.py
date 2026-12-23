# SPDX-License-Identifier: Apache-2.0
"""FYPA and FYTA beside eda-agent's own solvers on one job.

The programs are AGPL and not installed here: a stand-in with the same
command line answers for them. What is tested is what eda-agent does with
them: the rail and the powers it hands over, that the user's own board file
is never opened by them, and that a run which solved something else than
what was asked is an error, not a second opinion."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from eda_agent import simulation as sim
from eda_agent.layout.model import Component, Layer, LayoutBoard, Pad, PadCopper, Region
from eda_agent.simulation import altium_solvers as alt

FAKE = Path(__file__).parent / "fake_altium_solvers" / "solver.py"


@pytest.fixture(autouse=True)
def _jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_AGENT_SIM_JOBS", str(tmp_path / "jobs"))
    monkeypatch.setenv("EDA_AGENT_FEATURES_FILE", str(tmp_path / "features.json"))
    monkeypatch.delenv("FAKE_SOLVER", raising=False)


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(alt, "find", lambda name: {
        "available": True, "command": [sys.executable, str(FAKE)], "path": str(FAKE),
        "how": "test"})


def _pad(comp, name, x, y, net, layer="TopLayer"):
    return Pad(comp, name, x, y, net=net, copper=[PadCopper(layer, "rect", 100, 200)])


@pytest.fixture
def inputs(tmp_path):
    """A 5000 x 200 mil strip of +3V3 on top and the same of GND beneath,
    J1 at one end and U1 at the other."""
    ends = [("J1", 50.0), ("U1", 4950.0)]
    board = LayoutBoard(
        name="strip", outline=[(0, 0), (5000, 0), (5000, 200), (0, 200)],
        layers=[Layer("TopLayer", order=0, copper_mils=1.378),
                Layer("BottomLayer", order=1, copper_mils=1.378)],
        components=[Component(ref, x=x, y=100.0) for ref, x in ends],
        pads=[_pad(ref, "1", x, 100.0, "+3V3") for ref, x in ends]
        + [_pad(ref, "2", x, 100.0, "GND", "BottomLayer") for ref, x in ends],
        regions=[Region("TopLayer", [(0, 0), (5000, 0), (5000, 200), (0, 200)], net="+3V3"),
                 Region("BottomLayer", [(0, 0), (5000, 0), (5000, 200), (0, 200)], net="GND")])
    path = tmp_path / "board.json"
    path.write_text(json.dumps(board.to_dict()), encoding="utf-8")
    design = tmp_path / "mine" / "Strip.PcbDoc"
    design.parent.mkdir()
    design.write_bytes(b"saved board")
    return {"board": str(path), "pcbdoc": str(design)}


RAIL = {"net": "+3V3", "sources": [{"ref": "J1", "volts": 3.3}],
        "sinks": [{"ref": "U1", "amps": 2.0, "name": "the load"}]}
HEAT = {"powers": {"U1": 0.5}, "ambient_c": 40.0}


def _run(kind, engine, spec, inputs):
    r = sim.submit(kind, engine, spec, inputs)
    deadline = time.time() + 60
    while r.get("state") == "running" and time.time() < deadline:
        time.sleep(0.05)
        r = {**r, **sim.refresh(r["job"], engine)["runs"][engine]}
    return r


def _work(r):
    return Path(r["folder"]) / "work"


def test_the_rail_reaches_fypa_and_both_answers_compare(installed, inputs):
    own = _run("pdn-dc", "eda-agent", RAIL, inputs)
    r = _run("pdn-dc", "fypa", RAIL, inputs)
    assert own["state"] == "done", own
    assert r["state"] == "done", r
    assert own["job"] == r["job"]
    rail = json.loads((_work(r) / "rail.pdn.json").read_text())
    assert rail["ground_nets"] == ["GND"]
    row = rail["rails"][0]
    assert (row["source"]["refdes"], row["source"]["pins"]) == ("J1", ["J1_1"])
    assert row["loads"] == [{"role": "ic", "refdes": "U1", "pins": ["U1_1"],
                             "current": {"amps": 2.0}}]
    m = r["results"]["metrics"]
    assert m["supply_drop_mv:U1"]["value"] == pytest.approx(20.0)
    assert m["return_rise_mv:U1"]["value"] == pytest.approx(2.0)
    assert m["worst_drop_mv"]["value"] == pytest.approx(22.0)
    # 24.5 squares of 35 um copper between the pads' centres, less what the
    # pads short out: R = rho n / t, both ways.
    mine = own["results"]["metrics"]
    expect = 2.0 * 1.7241e-8 * 24.0 / (1.378 * 25.4e-6) * 1e3
    assert mine["supply_drop_mv:U1"]["value"] == pytest.approx(expect, rel=0.03)
    assert mine["return_rise_mv:U1"]["value"] == pytest.approx(expect, rel=0.03)
    cmp = sim.compare(r["job"])
    assert cmp["rel_tol"] == 0.10
    assert {"worst_drop_mv", "supply_drop_mv:U1", "return_rise_mv:U1", "supply_loss_mw"} <= {
        row["metric"] for row in cmp["metrics"]}


def test_the_programs_get_a_copy_of_the_board_never_the_users_file(installed, inputs):
    for kind, engine, spec in (("pdn-dc", "fypa", RAIL), ("board-thermal", "fyta", HEAT)):
        r = _run(kind, engine, spec, inputs)
        argv = json.loads((_work(r) / "fake_argv.json").read_text())
        assert Path(argv[1]) == _work(r) / "board.PcbDoc"
        assert Path(argv[1]).read_bytes() == b"saved board"
        assert not any("mine" in Path(a).parts for a in argv)
    assert [p.name for p in Path(inputs["pcbdoc"]).parent.iterdir()] == ["Strip.PcbDoc"]


def test_the_boards_own_loads_on_the_rail_make_it_another_problem(installed, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_SOLVER", "annotated")
    r = _run("pdn-dc", "fypa", RAIL, inputs)
    assert r["state"] == "failed" and "PDN_ annotations" in r["error"] and "U99" in r["error"]
    r = _run("board-thermal", "fyta", HEAT, inputs)
    assert r["state"] == "failed" and "U99 2 W" in r["error"]


def test_other_rails_in_the_return_copper_leave_the_totals_out(installed, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_SOLVER", "other-rail")
    r = _run("pdn-dc", "fypa", {**RAIL, "max_drop_pct": 1.0}, inputs)
    m = r["results"]["metrics"]
    assert m["supply_drop_mv:U1"]["value"] == pytest.approx(20.0)
    assert not [k for k in m if k.startswith(("return_", "worst_"))]
    assert "drop" not in {v["check"] for v in r["results"]["verdicts"]}
    assert any("+1V8" in n for n in r["results"]["notes"])


def test_the_heat_reaches_fyta_and_is_judged_by_its_rise(installed, inputs):
    r = _run("board-thermal", "fyta", {**HEAT, "airflow_ms": 2, "quality": "fine"}, inputs)
    assert r["state"] == "done", r
    argv = json.loads((_work(r) / "fake_argv.json").read_text())
    for pair in (["--ambient", "40"], ["--power", "U1=0.5"], ["--h-mode", "forced"],
                 ["--air-speed", "2"], ["--mesh-quality", "fine"]):
        i = argv.index(pair[0])
        assert argv[i:i + 2] == pair
    m = r["results"]["metrics"]
    assert m["board_rise_k:U1"]["value"] == pytest.approx(5.0)
    assert m["junction_rise_k:U1"]["value"] == pytest.approx(6.0)
    assert "46.0 C" in m["junction_rise_k:U1"]["display"]
    own = _run("board-thermal", "eda-agent", {**HEAT, "airflow_ms": 2, "quality": "fine"}, inputs)
    assert own["state"] == "done", own
    assert own["job"] == r["job"] and "board_rise_k:U1" in own["results"]["metrics"]
    assert sim.compare(r["job"])["rel_tol"] == 0.20


@pytest.mark.parametrize("mode, says", [("fail", "no copper on the board"),
                                        ("late", "the matrix is singular"),
                                        ("silent", "reading the board")])
def test_a_run_without_an_answer_fails_with_the_programs_words(installed, inputs, monkeypatch,
                                                               mode, says):
    monkeypatch.setenv("FAKE_SOLVER", mode)
    for kind, engine, spec in (("pdn-dc", "fypa", RAIL), ("board-thermal", "fyta", HEAT)):
        r = _run(kind, engine, spec, inputs)
        assert r["state"] == "failed" and says in r["error"], r


@pytest.mark.parametrize("kind, engine, spec, inp, says", [
    ("pdn-dc", "fypa", RAIL, {"pcbdoc": None}, "input pcbdoc"),
    ("board-thermal", "fyta", HEAT, {"pcbdoc": None}, "input pcbdoc"),
    ("pdn-dc", "fypa", {**RAIL, "sources": RAIL["sources"] * 2}, {}, "one source"),
    ("pdn-dc", "eda-agent", {**RAIL, "sinks": [{"ref": "U1"}]}, {}, "needs amps"),
    ("pdn-dc", "eda-agent", {**RAIL, "quality": "best"}, {}, "quality is one of"),
    ("board-thermal", "eda-agent", {"powers": {}}, {}, "powers is"),
    ("board-thermal", "fyta", {**HEAT, "orientation": "tilted"}, {}, "orientation is"),
])
def test_what_cannot_be_solved_is_said_before_anything_runs(installed, inputs, kind, engine, spec,
                                                            inp, says):
    given = {k: v for k, v in {**inputs, **inp}.items() if v}
    r = sim.submit(kind, engine, spec, given)
    assert not r["ok"] and says in r["error"], r


def test_one_part_given_two_currents_is_refused(installed, inputs):
    r = _run("pdn-dc", "eda-agent", {**RAIL, "sinks": [{"ref": "U1", "amps": 1},
                                                       {"pads": ["U1.1"], "amps": 1}]}, inputs)
    assert r["state"] == "failed" and "U1 is named twice" in r["error"]


def test_a_sink_over_two_parts_is_refused(installed, inputs):
    r = _run("pdn-dc", "fypa", {**RAIL, "sinks": [{"pads": ["U1.1", "J1.1"], "amps": 1}]}, inputs)
    assert r["state"] == "failed" and "name one part" in r["error"]


def test_where_the_programs_are_looked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(alt.shutil, "which", lambda n: None)
    monkeypatch.delenv("EDA_AGENT_FYPA", raising=False)
    found = alt.find("fypa")
    assert not found["available"] and "EDA_AGENT_FYPA" in found["how"]
    folder = tmp_path / "FYPA"
    folder.mkdir()
    (folder / "FYPA.py").write_text("")
    monkeypatch.setenv("EDA_AGENT_FYPA", str(folder))
    assert not alt.find("fypa")["available"]  # no .venv: nothing to run it with
    python = folder / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    assert alt.find("fypa")["command"] == [str(python), str(folder / "FYPA.py")]
    monkeypatch.setenv("EDA_AGENT_FYPA", str(folder / "FYPA.py"))
    assert alt.find("fypa")["command"] == [str(python), str(folder / "FYPA.py")]
    exe = tmp_path / "FYPA.exe"
    exe.write_text("")
    monkeypatch.setenv("EDA_AGENT_FYPA", str(exe))
    assert alt.find("fypa")["command"] == [str(exe)]


def test_not_installed_the_engine_says_which_feature_is_missing(inputs, monkeypatch, tmp_path):
    monkeypatch.setenv("EDA_AGENT_FYPA", str(tmp_path / "nowhere"))
    r = sim.submit("pdn-dc", "fypa", RAIL, inputs)
    assert not r["ok"] and r["feature"] == "fypa" and "not available" in r["error"]
