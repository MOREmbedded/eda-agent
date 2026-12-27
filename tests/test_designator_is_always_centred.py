# SPDX-License-Identifier: Apache-2.0
"""A footprint's .Designator is a String, centre/centre justified, at the
rule's Location (0, 0) and on the rule's layer, every time.

It went out left-bottom justified three times with the rule answered
"pass" by hand. Now: lib_add_footprint_text refuses any other
.Designator and reads the one Altium kept back, lib_verify_item checks
the justification, and the rules gate counts this rule only from that
automatic check.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from eda_agent import library_verify as lv
from eda_agent.library_verify import Rule
from eda_agent.tools import library

PAS = Path(__file__).resolve().parents[1] / "scripts" / "altium"


#: Where Altium 26.12 says a 1 mm .Designator is that Properties shows
#: centred at 0, 0 (read live 2026-12-24, and stored in 33 library files).
CORNER = {"x": -4.998387, "y": -0.333225}


def _snap(**row):
    text_row = {"text": ".Designator", "layer": "Mechanical19", "multiline": False,
                "justification": 5, "height": 1.0, "stroke_width": 0.13, "text_kind": 0,
                "font_id": 1, "rotation": 0, "mirrored": False,
                "justified": True, "anchor_x": 0, "anchor_y": 0, **CORNER, **row}
    return {"primitives": {"texts": [{"text": ".Designator", "layer": "Mechanical19",
                                      "x": text_row["x"], "y": text_row["y"]}]},
            "text_rows": [text_row]}


RULE = Rule("footprint.designator-string", params={"layer": "Mechanical19"})


def _check(snap):
    return lv.check_designator(RULE, snap)


def test_a_centred_string_passes():
    res = _check(_snap())
    assert res["status"] == "pass" and "center" in res["message"]


@pytest.mark.parametrize("code,name", [(3, "bottom_left"), (0, "none"), (1, "top_left")])
def test_a_string_at_0_0_that_is_not_centred_fails(code, name):
    res = _check(_snap(justification=code, x=0, y=0))
    assert res["status"] == "fail"
    assert name in res["message"] and "center" in res["message"]


def test_an_unread_justification_is_not_a_pass():
    res = _check(_snap(justification=None))
    assert res["status"] == "unknown" and "justification not read" in res["message"]


def test_a_centred_string_with_its_corner_on_the_origin_fails():
    """Properties shows centre at 0, 0, yet the text starts at the origin."""
    res = _check(_snap(x=0, y=0))
    assert res["status"] == "fail" and "drawn centred on (4.998, 0.333) mm" in res["message"]


#: What Altium 26.12 answered for a .Designator placed through its API at
#: 0, 0 with justification 5 (2026-12-27): in the right place, and its
#: justification not in use. The library file says so in byte 240.
NOT_USED = {"justified": False, "x": -4.998387, "y": -0.333334,
            "anchor_x": -4.998387, "anchor_y": -0.333334}


def test_a_justification_altium_does_not_use_fails():
    res = _check(_snap(**NOT_USED))
    assert res["status"] == "fail"
    assert "does not use it" in res["message"] and "Location (-4.998, -0.333) mm" in res["message"]


@pytest.mark.parametrize("over", [{"justified": None}, {"justified": ""},
                                  {"justified": False}])
def test_a_justification_not_known_to_be_used_is_unknown(over):
    """Not read (an older script), or the flag says no while the text has
    an anchor of its own: neither a pass nor a fail."""
    res = _check(_snap(**over))
    assert res["status"] == "unknown" and "uses its justification" in res["message"]
    snap = _snap(**over)
    snap["primitives"]["texts"][0].update({"x1": -5, "y1": -0.5, "x2": 5, "y2": 0.5})
    assert _check(snap)["status"] == "unknown"


def test_an_anchor_altium_never_set_is_not_a_location():
    where, why = lv.designator_location(_snap(anchor_x=-54999.7, anchor_y=-54999.7)["text_rows"][0])
    assert where is None and "anchor" in why


@pytest.mark.parametrize("over,where", [
    ({}, (0, 0)),
    ({"anchor_x": 0.5, "anchor_y": -1}, (0.5, -1)),
    ({"text_kind": 1, "font_id": 3, "mirrored": "true"}, (0, 0)),   # any font: the anchor says it
    ({"justification": 3, "x": 0, "y": 0}, (0, 0)),
    (NOT_USED, (-4.998387, -0.333334)),
    ({"multiline": True, "x": -5.1284, "y": -0.7964}, (-5.1284, -0.7964)),  # a Frame
])
def test_the_location_is_the_anchor_of_a_justified_text(over, where):
    got, why = lv.designator_location(_snap(**over)["text_rows"][0])
    assert why == "" and got == pytest.approx(where, abs=1e-6)


@pytest.mark.parametrize("over,centre", [
    ({}, (0, 0)),
    ({"x": -4.9974, "y": -0.3592}, (0.001, -0.026)),     # a library file 26 um off
    ({"height": 0.5, "x": -2.4992, "y": -0.1666}, (0, 0)),
    ({"rotation": 90, "x": 0.333225, "y": -4.998387}, (0, 0)),
])
def test_the_drawn_centre_is_worked_out_from_the_corner(over, centre):
    row = _snap(**over)["text_rows"][0]
    assert lv.designator_centre(row) == pytest.approx(centre, abs=1e-4)
    assert lv.designator_faults(row) == ([], [])


@pytest.mark.parametrize("over", [{"text_kind": 1}, {"font_id": 3}, {"mirrored": "true"},
                                  {"height": None}])
def test_a_text_whose_size_is_not_known_has_no_drawn_centre(over):
    assert lv.designator_centre(_snap(**over)["text_rows"][0]) is None


TOP = Rule("footprint.designator-string",
           params={"layer": "Top Designator", "mech": 19, "tol_mm": 0.001})


def test_the_layer_by_the_name_the_library_gives_it():
    by_name = Rule(TOP.id, params={"layer": "Top Designator"})
    snap = lv.name_layers(_snap(), [{"layer": "Mechanical19", "name": "Top Designator"}])
    assert lv.check_designator(by_name, snap)["status"] == "pass"
    snap = lv.name_layers(_snap(), [{"layer": "Mechanical19", "name": "Bottom Courtyard"}])
    res = lv.check_designator(by_name, snap)
    assert res["status"] == "fail" and "Mechanical19 (Bottom Courtyard)" in res["message"]
    # Names not read: neither on it nor off it.
    res = lv.check_designator(by_name, _snap())
    assert res["status"] == "unknown" and "was not read" in res["message"]
    # The rule's number settles it without a name.
    assert lv.check_designator(TOP, _snap())["status"] == "pass"
    assert lv.check_designator(Rule(TOP.id, params={"layer": "Mechanical1"}),
                               _snap())["status"] == "fail"


def test_the_assembly_marker_layer_by_its_name():
    rule = Rule("footprint.pin1-assembly-marker",
                params={"layer": "Top Assembly", "triangle_leg_mm": 0.75, "circle_r_mm": 0.5})
    snap = {"primitives": {
        "regions": [{"layer": "Mechanical11", "area": 0.28125}],
        "arcs": [{"layer": "Mechanical11", "r": 0.5, "start": 0, "end": 360}]}}
    assert lv.check_pin1_assembly(rule, snap)["status"] == "unknown"
    lv.name_layers(snap, [{"layer": "Mechanical11", "name": "Top Assembly"}])
    assert lv.check_pin1_assembly(rule, snap)["status"] == "pass"


def test_a_workspace_rule_without_justification_still_wants_centre():
    rule = Rule("footprint.designator-string", params={"layer": "Mechanical19"})
    assert lv._params(rule)["justification"] == "center"


@pytest.mark.parametrize("name,code", [("center", 5), ("Center", 5), ("CENTER/CENTER", 5),
                                       ("centre", 5), ("middle", 5), ("bottom_left", 3),
                                       ("Bottom-Left", 3), ("nonsense", None)])
def test_justification_names(name, code):
    assert lv.justification_code(name) == code


@pytest.mark.parametrize("a,b,same", [("M19", "Mechanical19", True),
                                      ("Mechanical 19", "mechanical layer 19", True),
                                      ("Top Designator", "top designator", True),
                                      ("M19", "Mechanical11", False),
                                      ("Mechanical1", "Mechanical19", False),
                                      ("TopOverlay", "Mechanical19", False)])
def test_layer_names(a, b, same):
    assert lv.same_layer(a, b) is same


def test_rows_read_the_justification():
    spec_and_get = (PAS / "RowsPcbLibMore.pas").read_text(encoding="utf-8")
    assert "|justification:i:r" in spec_and_get
    assert "'justification': V := IntToStr(Txt.MultilineTextAutoPosition);" in spec_and_get
    assert "|justified:b:r|anchor_x:l:r|anchor_y:l:r" in spec_and_get
    assert "'justified':     V := BoolToJsonStr(Txt.AdvanceSnapping);" in spec_and_get


def test_the_handler_reads_the_justification_back():
    text = (PAS / "Library.pas").read_text(encoding="utf-8")
    start = re.search(r"^Function Lib_AddFootprintText\b", text, re.M).start()
    end = re.search(r"^Function ", text[start + 10:], re.M).start() + start + 10
    body = text[start:end]
    assert "JustRead := Text.MultilineTextAutoPosition" in body
    assert '"justification_read":' in body


def test_the_handler_puts_the_corner_where_the_centre_lands_on_x_y():
    text = (PAS / "Library.pas").read_text(encoding="utf-8")
    start = re.search(r"^Function Lib_AddFootprintText\b", text, re.M).start()
    body = text[start:re.search(r"^Function ", text[start + 10:], re.M).start() + start + 10]
    single = body[body.index("If SingleLine And (Just > 0)"):]
    assert "FX := Round(FrameW / 2) - Text.Width;" in single
    assert "FY := Round(Text.Size / 3);" in single
    # Then the justification is put to use, with the anchor on x, y.
    used = single.index("Text.AdvanceSnapping := True;")
    assert used > single.index("Text.XLocation := CornerX;")
    assert used < single.index("Text.TTFInvertedTextJustify := Just;")
    assert single.index("Text.SnapPointX := AnchorX;") > used
    assert single.index("Text.SnapPointY := AnchorY;") > used
    # The frame of a 1 mm .Designator with a 0.13 mm stroke is 10.2568 mm wide.
    assert 10.2568 / 2 - 0.13 == pytest.approx(-CORNER["x"], abs=1e-4)
    assert 1 / 3 == pytest.approx(-CORNER["y"], abs=2e-4)


def test_the_verify_snapshot_asks_for_the_justification():
    src = (Path(library.__file__).parent / "library_verify.py").read_text(encoding="utf-8")
    assert "multiline,justification," in src and "justified,anchor_x,anchor_y" in src


# --- the tool -------------------------------------------------------------------

class _Bridge:
    def __init__(self, reply):
        self.reply = reply
        self.sent = []

    async def send_command_async(self, command, params=None, timeout=None):
        self.sent.append((command, params))
        return dict(self.reply)


def _tool(monkeypatch, reply, rule_params=None):
    bridge = _Bridge(reply)
    monkeypatch.setattr(library, "get_bridge", lambda: bridge)
    params = dict(lv.DEFAULTS["footprint.designator-string"])
    params.update(rule_params or {})
    monkeypatch.setattr(library, "_designator_rule_params", lambda: params)
    tools = {}

    class Mcp:
        def tool(self, *a, **k):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

        def __getattr__(self, name):
            return lambda *a, **k: (lambda fn: fn)

    library.register_library_tools(Mcp())
    return tools["lib_add_footprint_text"], bridge


GOOD = {"success": True, "multiline": False, "justification_read": 5,
        "x_read_mm": -2.4992, "y_read_mm": -0.1666,
        "justified": True, "anchor_x_read_mm": 0, "anchor_y_read_mm": 0}


def test_a_bare_designator_call_makes_a_centred_string_on_the_rule_layer(monkeypatch):
    add, bridge = _tool(monkeypatch, GOOD, {"layer": "Mechanical19"})
    out = asyncio.run(add(text=".Designator", units="mm", size=0.5))
    assert out.get("ok") is not False, out
    sent = bridge.sent[-1][1]
    assert sent["justification"] == "center" and sent["single_line"] == "true"
    assert sent["layer"] == "Mechanical19" and sent["x"] == "0" and sent["y"] == "0"


@pytest.mark.parametrize("kwargs,why", [
    ({"single_line": False}, "Frame"),
    ({"frame_width": 2.0}, "Frame"),
    ({"justification": "bottom_left"}, "center/center"),
    ({"x": 0.5}, "goes at"),
    ({"layer": "Mechanical11"}, "Mechanical19 only"),
    ({"layer": "TopOverlay"}, "Mechanical19 only"),
])
def test_any_other_designator_is_refused_before_altium(monkeypatch, kwargs, why):
    add, bridge = _tool(monkeypatch, GOOD, {"layer": "Mechanical19"})
    out = asyncio.run(add(text=".Designator", units="mm", **kwargs))
    assert out["ok"] is False and why in out["reason"]
    assert out["rule"] == "footprint.designator-string"
    assert bridge.sent == []


def test_the_rule_layer_by_another_name_goes_through(monkeypatch):
    add, bridge = _tool(monkeypatch, GOOD, {"layer": "Mechanical 19"})
    out = asyncio.run(add(text=".Designator", units="mm", layer="M19", size=0.5))
    assert out.get("ok") is not False and bridge.sent


@pytest.mark.parametrize("reply,problem", [
    ({**GOOD, "justification_read": 3}, "bottom_left"),
    ({**GOOD, "multiline": True}, "FRAME"),
    ({**GOOD, "anchor_x_read_mm": -0.4}, "Location X"),
    ({**GOOD, "x_read_mm": 0, "y_read_mm": 0}, "drawn centred on (2.499"),
    ({**GOOD, "justified": False, "anchor_x_read_mm": -2.4992, "anchor_y_read_mm": -0.1666},
     "does not use it"),
    ({k: v for k, v in GOOD.items() if k != "justified"}, "uses its justification was not read"),
    ({k: v for k, v in GOOD.items() if k != "justification_read"}, "not read back"),
])
def test_what_altium_kept_is_read_back(monkeypatch, reply, problem):
    add, _bridge = _tool(monkeypatch, reply, {"layer": "Mechanical19"})
    out = asyncio.run(add(text=".Designator", units="mm", size=0.5))
    assert out["ok"] is False
    assert any(problem in p for p in out["designator_problems"])


def test_other_texts_are_untouched(monkeypatch):
    add, bridge = _tool(monkeypatch, {"success": True}, {"layer": "Mechanical19"})
    out = asyncio.run(add(text="NOTE", x=3, y=4, justification="bottom_left"))
    assert out == {"success": True}
    sent = bridge.sent[-1][1]
    assert sent["layer"] == "TopOverlay" and sent["justification"] == "bottom_left"
    assert "single_line" not in sent
