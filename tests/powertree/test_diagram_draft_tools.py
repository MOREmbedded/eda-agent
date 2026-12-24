# SPDX-License-Identifier: Apache-2.0
"""The diagram, the draft from a netlist, and the two tools."""

import asyncio
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from mcp.server.fastmcp import FastMCP

from eda_agent.powertree import load_tree, solve_tree
from eda_agent.powertree.diagram import draw, eng
from eda_agent.powertree.draft import draft_tree
from eda_agent.powertree.layout import boxes_of, place
from eda_agent.tools import power_tree

from .trees import hub, simple


@pytest.mark.parametrize("x, text", [(0.035, "35 mA"), (0.9999, "1 A"), (4.2e-6, "4.2 uA"),
                                     (1e-12, "<1 nA"), (0, "0 A"), (12.34, "12.3 A")])
def test_figures_are_short(x, text):
    assert eng(x, "A") == text


def test_no_line_to_a_box_passes_behind_another():
    boxes = boxes_of(load_tree(hub()))
    place(boxes)
    seen = {}
    for b in boxes:
        feeder = next((f for f in boxes if b.feed in f.rails), None)
        for other in boxes:
            if feeder and other is not b and feeder.col < other.col < b.col:
                top, end = (other.out_rows or [other.row])[0], (other.out_rows or [other.row])[-1]
                assert not top - 0.4 < b.row < end + 0.4
        assert (b.col, b.row) not in seen
        seen[(b.col, b.row)] = b.id


@pytest.mark.parametrize("mode", ["sleep", "active", "transmit"])
def test_the_diagram_names_every_part_and_rail(mode):
    tree = load_tree(hub())
    svg = draw(tree, solve_tree(tree), mode)
    said = [e.text for e in ET.fromstring(svg).iter() if e.tag.endswith("text")]
    for p in tree.parts:
        assert p.id in said and all(r in said for r in p.rails)


def test_the_diagram_shows_what_is_wrong_and_escapes_names():
    d = simple({"id": "U<1>", "kind": "ldo", "from": "VIN", "rail": "O", "v_out": 5, "i_max": 1},
               {"id": "L", "kind": "load", "from": "O", "i": 2}, {"id": "M", "kind": "load",
                                                                  "from": "O"})
    tree = load_tree(d)
    said = " ".join(e.text or "" for e in ET.fromstring(draw(tree, solve_tree(tree), "normal")).iter())
    assert "over its 1 A limit" in said and "counted as 0: M" in said


def test_a_collapsed_mode_still_draws():
    tree = load_tree(simple({"id": "R", "kind": "series", "from": "VIN", "rail": "V", "r": 1},
                            {"id": "L", "kind": "load", "from": "V", "p": 500}))
    ET.fromstring(draw(tree, solve_tree(tree), "normal"))


def _pins(**parts):
    return [{"component": ref, "pin": str(k), "pin_name": name, "net": net}
            for ref, pins in parts.items() for k, (name, net) in enumerate(pins, 1)]


BOARD = _pins(
    J1=[("1", "VIN_12V"), ("2", "GND")],
    F1=[("1", "VIN_12V"), ("2", "VIN_F")],
    U1=[("VIN", "VIN_F"), ("SW", "NetL1_1"), ("FB", "NetR1_1"), ("GND", "GND"), ("EN", "VIN_F")],
    L1=[("1", "NetL1_1"), ("2", "+5V")],
    U2=[("IN", "+5V"), ("OUT", "+3V3"), ("GND", "GND")],
    U3=[("VDD", "+3V3"), ("VSS", "GND"), ("PA0", "SIG")],
    U4=[("VCC", "+5V"), ("GND", "GND"), ("OUT", "SIG"), ("IN+", "SIG2")],
    FB1=[("1", "+3V3"), ("2", "VDDA")],
    U5=[("AVDD", "VDDA"), ("GND", "GND")],
    R1=[("1", "NetR1_1"), ("2", "+5V")],
    C1=[("1", "+5V"), ("2", "GND")],
    J2=[("1", "+3V3"), ("2", "GND")])
NAMES = [{"designator": "U1", "comment": "BUCK-1"}, {"designator": "FB1", "comment": "600R"},
         {"designator": "R1", "comment": "100k"}]


def test_a_draft_follows_the_power_from_the_connector_to_the_chips():
    got = draft_tree(BOARD, NAMES, "Board")
    parts = {p["id"]: p for p in got["tree"]["parts"]}
    chain = {k: (p["kind"], p.get("from"), p.get("rail")) for k, p in parts.items()}
    assert chain == {
        "J1": ("source", None, "VIN_12V"), "F1": ("series", "VIN_12V", "VIN_F"),
        "U1": ("converter", "VIN_F", "+5V"), "U2": ("ldo", "+5V", "+3V3"),
        "FB1": ("series", "+3V3", "VDDA"), "U3": ("load", "+3V3", None),
        "U4": ("load", "+5V", None), "U5": ("load", "VDDA", None)}
    assert (parts["J1"]["v"], parts["U1"]["v_out"], parts["U2"]["v_out"]) == (12, 5, 3.3)
    assert parts["U1"]["topology"] == "buck" and parts["U1"]["part"] == "BUCK-1"
    assert any("U3" in f and "current" in f for f in got["to_fill"])
    assert any("J2" in n for n in got["notes"])
    result = solve_tree(load_tree(got["tree"]))
    assert set(result["unknown_loads"]) == {"U3", "U4", "U5"} and result["pass"] is None


def test_a_boost_is_recognised_by_its_inductor():
    got = draft_tree(_pins(
        BT1=[("+", "VBAT"), ("-", "GND")], L1=[("1", "VBAT"), ("2", "SWN")],
        U1=[("VIN", "VBAT"), ("SW", "SWN"), ("VOUT", "+5V"), ("GND", "GND")]), [])
    u = next(p for p in got["tree"]["parts"] if p["id"] == "U1")
    assert (u["from"], u["rail"], u["topology"]) == ("VBAT", "+5V", "boost")
    assert any("the voltage of VBAT" in f for f in got["to_fill"])


@pytest.mark.parametrize("ohms, kind", [("0R1", "series"), ("10k", "source")])
def test_only_a_low_resistor_carries_a_supply(ohms, kind):
    got = draft_tree(_pins(
        J1=[("1", "+5V"), ("2", "GND")], R1=[("1", "+5V"), ("2", "VDD_A")],
        U1=[("VDD", "VDD_A"), ("GND", "GND")]), [{"designator": "R1", "comment": ohms}])
    assert next(p for p in got["tree"]["parts"] if p.get("rail") == "VDD_A")["kind"] == kind


def _call(name, **args):
    mcp = FastMCP("t")
    power_tree.register_power_tree_tools(mcp)
    return asyncio.run(mcp._tool_manager.get_tool(name).fn(**args))


def test_the_calc_tool_writes_its_files(tmp_path):
    r = _call("design_calc_power_tree", tree=hub(), png=False, out_dir=str(tmp_path),
              parts_of="transmit")
    assert r["ok"] and "parts" in r["modes"]["transmit"] and "parts" not in r["modes"]["sleep"]
    assert len(r["files"]["diagrams"]) == 3
    assert all(Path(f["svg"]).exists() for f in r["files"]["diagrams"].values())
    back = _call("design_calc_power_tree", tree_path=r["files"]["ltpowerplanner"]["file"],
                 tab="active typical", write_files=False)
    assert back["modes"]["nominal"]["p_in"] == pytest.approx(r["modes"]["active"]["p_in"], rel=1e-4)
    assert back["tree"]["parts"] and "files" not in back


def test_the_calc_tool_says_what_is_wrong(tmp_path):
    assert "one of them" in _call("design_calc_power_tree")["error"]
    assert "cannot read" in _call("design_calc_power_tree", tree_path=str(tmp_path / "no.yaml"))["error"]
    assert "no mode" in _call("design_calc_power_tree", tree=hub(), parts_of="x")["error"]


class _Bridge:
    def __init__(self):
        self.sent = []

    async def send_command_async(self, command, params, timeout=None):
        self.sent.append(command)
        return {"pins": BOARD} if command == "project.get_nets" else {"components": NAMES}


def test_the_plan_tool_only_reads_and_never_overwrites(tmp_path, monkeypatch):
    bridge = _Bridge()
    monkeypatch.setattr(power_tree, "get_bridge", lambda: bridge)
    out = tmp_path / "tree.yaml"
    r = _call("design_plan_power_tree", project_path="Board.PrjPcb", out_path=str(out))
    assert r["ok"] and yaml.safe_load(out.read_text(encoding="utf-8")) == r["tree"]
    assert bridge.sent == ["project.get_nets", "project.get_bom"]
    assert "exists" in _call("design_plan_power_tree", out_path=str(out))["error"]
