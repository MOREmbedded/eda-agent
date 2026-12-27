# SPDX-License-Identifier: Apache-2.0
"""The library gate: each automatic rule check on made-up footprint and
symbol snapshots, rule params overriding defaults, and the tool reading a
fake bridge."""
from __future__ import annotations

import asyncio

import pytest

from eda_agent import library_verify as lv
from eda_agent.library_verify import Rule


def _pad(name, x, y, w=0.6, h=0.3, shape="RoundedRectangle", rotation=0):
    return {"name": name, "x_mm": x, "y_mm": y, "w_mm": w, "h_mm": h,
            "shape": shape, "rotation": rotation}


def _footprint(**over):
    prims = {
        "texts": [{"text": ".Designator", "layer": "Top Designator", "x1": -1.0, "y1": -0.5,
                   "x2": 1.0, "y2": 0.5}],
        "tracks": [{"layer": "Top Overlay", "x1": -2, "y1": 1.5, "x2": 2, "y2": 1.5, "width": 0.15}],
        "arcs": [{"layer": "Top Overlay", "xc": -2.5, "yc": 1.5, "r": 0.125, "start": 0,
                  "end": 360, "width": 0.25},
                 {"layer": "Top Assembly", "xc": -1, "yc": 0.5, "r": 0.5, "start": 0,
                  "end": 360, "width": 0.1}],
        "regions": [{"layer": "Top Assembly", "x1": -1.5, "y1": 0.25, "x2": -0.75, "y2": 1.0,
                     "area": 0.28125}],
        "fills": [],
        "body_models": [{"has_model": True, "identifier": "QFN16"}],
    }
    prims.update(over.pop("prims", {}))
    snap = {"primitives": prims,
            "pads": [_pad("1", -0.75, 0), _pad("2", 0.75, 0)],
            "text_rows": [{"text": ".Designator", "layer": "Top Designator", "multiline": False,
                           "justification": 5, "justified": True,
                           "anchor_x": 0, "anchor_y": 0}]}
    snap.update(over)
    return snap


MARKER = {"layer": "Top Assembly", "triangle_leg_mm": 0.75, "circle_r_mm": 0.5}


def _status(report, rid):
    return next(r for r in report["results"] if r["rule"] == rid)["status"]


def test_a_clean_footprint_passes_every_check():
    rules = lv.default_rules("footprint") + [
        Rule("footprint.pin1-assembly-marker", params=MARKER),
        Rule("footprint.silk-pin1-dot", params={"sizes": [[0.125, 0.25], [0.1, 0.2]]}),
        Rule("footprint.mm-on-grid", params={"grid_mm": 0.025}),
        Rule("footprint.designator-string", params={"layer": "Top Designator"})]
    by_id = {r.id: r for r in rules}
    report = lv.verify("footprint", _footprint(), by_id.values())
    assert report["verdict"] == "pass", report
    assert report["summary"]["fail"] == 0


def test_a_frame_designator_fails_and_names_it():
    snap = _footprint(text_rows=[{"text": ".Designator", "layer": "Top Designator",
                                  "multiline": "true"}])
    report = lv.verify("footprint", snap, [Rule("footprint.designator-string")])
    res = report["results"][0]
    assert res["status"] == "fail" and "FRAME" in res["message"]
    assert report["verdict"] == "fail"


def test_designator_off_centre_on_a_second_layer_or_unread():
    texts = [{"text": ".Designator", "layer": "Top Designator", "x1": -5.128, "y1": -0.796,
              "x2": 0.0, "y2": 0.204},
             {"text": ".designator", "layer": "Top Assembly", "x1": -1, "y1": -1, "x2": 1, "y2": 1}]
    report = lv.verify("footprint", _footprint(prims={"texts": texts}),
                       [Rule("footprint.designator-string", params={"layer": "Top Designator"})])
    msg = report["results"][0]["message"]
    assert "2 .Designator texts" in msg and "centre at" in msg
    unread = lv.verify("footprint", _footprint(text_rows=[]), [Rule("footprint.designator-string")])
    assert unread["results"][0]["status"] == "unknown"
    assert unread["verdict"] == "warn"


def test_silk_over_a_pad_fails_and_a_rotated_pad_counts():
    over = {"tracks": [{"layer": "Top Overlay", "x1": -2, "y1": 0.1, "x2": 2, "y2": 0.1,
                        "width": 0.15}]}
    report = lv.verify("footprint", _footprint(prims=over), [Rule("footprint.silk-not-on-pads")])
    assert report["results"][0]["status"] == "fail"
    assert report["results"][0]["details"]["hits"][0]["gap_mm"] < 0
    # a 2 mm long pad turned 90 degrees reaches y = 1.0: a track at 0.95 hits it
    rotated = _footprint(pads=[_pad("1", 0, 0, w=2.0, h=0.3, shape="Rectangular", rotation=90)],
                         prims={"tracks": [{"layer": "Top Overlay", "x1": -1, "y1": 0.95,
                                            "x2": 1, "y2": 0.95, "width": 0.05}],
                                "arcs": []})
    assert lv.verify("footprint", rotated,
                     [Rule("footprint.silk-not-on-pads")])["results"][0]["status"] == "fail"
    clear = lv.verify("footprint", _footprint(), [Rule("footprint.silk-not-on-pads",
                                                       params={"clearance_mm": 0.1})])
    assert clear["results"][0]["status"] == "pass"


def test_gap_geometry():
    a = lv.Shape([((0, 0), (1, 0))], radius=0.1)
    b = lv.Shape([((0, 1), (1, 1))], radius=0.1)
    assert lv.gap(a, b) == pytest.approx(0.8)
    box = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    inner = lv.Shape([((0, 0), (0.1, 0))])
    poly = lv.Shape([(box[i], box[(i + 1) % 4]) for i in range(4)], polygon=box)
    assert lv.gap(inner, poly) == 0.0


def test_grid_marker_dot_and_model_checks():
    off = _footprint(pads=[_pad("1", -0.7512, 0), _pad("2", 0.75, 0)])
    assert lv.verify("footprint", off, [Rule("footprint.mm-on-grid", params={"grid_mm": 0.025})]
                     )["results"][0]["status"] == "fail"
    assert lv.verify("footprint", off, [Rule("footprint.mm-on-grid")])["results"][0]["status"] \
        == "manual"
    no_tri = _footprint(prims={"regions": []})
    res = lv.verify("footprint", no_tri, [Rule("footprint.pin1-assembly-marker",
                                               params=MARKER)])["results"][0]
    assert res["status"] == "fail" and "triangle" in res["message"]
    assert lv.verify("footprint", _footprint(), [Rule("footprint.pin1-assembly-marker")]
                     )["results"][0]["status"] == "manual"
    small_dot = _footprint(prims={"arcs": [{"layer": "Top Overlay", "xc": 0, "yc": 2,
                                            "r": 0.3, "start": 0, "end": 360, "width": 0.1}]})
    assert lv.verify("footprint", small_dot, [Rule("footprint.silk-pin1-dot",
                                                   params={"sizes": [[0.125, 0.25]]})]
                     )["results"][0]["status"] == "fail"
    assert lv.verify("footprint", small_dot, [Rule("footprint.silk-pin1-dot")]
                     )["results"][0]["status"] == "manual"
    assert lv.verify("footprint", _footprint(prims={"body_models": []}), [Rule("model3d.linked")]
                     )["results"][0]["status"] == "fail"


def _pins(**over):
    pins = [{"designator": str(i), "name": f"P{i}", "x": 0, "y": -100 * i, "length": 300,
             "description": f"pin {i}", "color": 5050912} for i in range(1, 5)]
    for i, changes in over.items():
        pins[int(i) - 1].update(changes)
    return pins


def test_symbol_checks():
    rules = [Rule("symbol.pin-description"), Rule("symbol.pin-color", params={"color": 5050912}),
             Rule("symbol.pin-length", params={"length_mil": 300}), Rule("symbol.pins-on-grid")]
    assert lv.verify("symbol", {"pins": _pins()}, rules)["verdict"] == "pass"
    bad = {"pins": _pins(**{"2": {"description": "", "color": 0, "length": 200, "y": -250}})}
    report = lv.verify("symbol", bad, rules)
    assert report["summary"]["fail"] == 4
    assert all(r["details"]["pins"] == ["2"] for r in report["results"])


def test_symbol_against_a_pin_table():
    table = [{"number": "1", "name": "P1"}, {"number": "2", "name": "P_2"},
             {"number": "3", "name": "VDD"}, {"number": "5", "name": "X"}]
    res = lv.verify("symbol", {"pins": _pins(), "pin_table": table},
                    [Rule("symbol.pins-match-table")])["results"][0]
    assert res["status"] == "fail"
    assert res["details"]["missing"] == ["5"] and res["details"]["extra"] == ["4"]
    assert [r["pin"] for r in res["details"]["renamed"]] == ["3"]


def test_rules_without_a_check_are_manual_and_other_kinds_skipped():
    rules = lv.as_rules([
        {"id": "symbol.nc-pin-not-logic", "applies_to": ["symbol"], "rule": "NC pins..."},
        {"id": "footprint.rule-check", "applies_to": "footprint", "rule": "run CRC"},
        {"id": "symbol.pin-description", "applies_to": ["symbol"], "params": {}}])
    report = lv.verify("symbol", {"pins": _pins()}, rules)
    assert [m["rule"] for m in report["manual"]] == ["symbol.nc-pin-not-logic"]
    assert [r["rule"] for r in report["results"]] == ["symbol.pin-description"]


def test_tool_reads_the_bridge_and_applies_rule_overrides(monkeypatch, tmp_path):
    from eda_agent.tools import library_verify as tool

    snap = _footprint()

    class Bridge:
        async def send_command_async(self, command, params, **_kw):
            if command == "library.get_footprint_primitives":
                return snap["primitives"]
            if command == "library.get_pad_geometry":
                return {"pads": snap["pads"]}
            if command == "library.get_mech_layers":
                return {"layers": [{"layer": "Mechanical19", "name": "Top Designator"}]}
            if command == "rows.list_kinds":
                return {"kinds": [{"doc": "pcblib", "kind": "text", "fields": [
                    {"name": "text", "type": "s"}, {"name": "layer", "type": "s"},
                    {"name": "multiline", "type": "b"}]}]}
            if command == "rows.read_rows":
                return {"fields": ["id", "text", "layer", "multiline"],
                        "rows": [["7", ".Designator", "Mechanical19", "true"]]}
            raise AssertionError(command)

    monkeypatch.setattr(tool, "get_bridge", lambda: Bridge())
    found = {}

    class Mcp:
        def tool(self):
            def keep(fn):
                found[fn.__name__] = fn
                return fn
            return keep

    tool.register_library_verify_tools(Mcp())
    report = asyncio.run(found["lib_verify_item"](
        "footprint", "QFN16", workspace=str(tmp_path),
        rules=[{"id": "footprint.designator-string", "severity": "must",
                "params": {"layer": "Top Designator"}}]))
    assert report["ok"] and report["verdict"] == "fail"
    res = next(r for r in report["results"] if r["rule"] == "footprint.designator-string")
    assert "FRAME" in res["message"] and "not on" not in res["message"]
    assert report["verdicts"]["footprint.designator-string"].startswith("fail: ")
    assert report["verdicts"]["footprint.silk-not-on-pads"] == "pass"
    bad = asyncio.run(found["lib_verify_item"]("thing", "x"))
    assert bad["ok"] is False
