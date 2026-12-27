# SPDX-License-Identifier: Apache-2.0
"""The finishing recipes: marks copied from a reference footprint to the
right corner (mirrored too), the .Designator rebuilt from rule + reference
style, manual steps when nothing can be copied, the silk dot refused near
copper, symbol pins filled from a pin table, and the tool driving a fake
bridge to a passing gate."""
from __future__ import annotations

import asyncio
import copy

from eda_agent.library_finish import corner_frame, plan_footprint, plan_symbol, reference_marks
from eda_agent.library_verify import Rule

ASM = "Mechanical11"

#: Per mm of height, from a centred .Designator's Location to the corner
#: Altium's API gives as its x, y.
CORNER = (-4.998387, -0.333225)
RULES = [
    Rule("footprint.designator-string", params={"layer": "Mechanical19"}),
    Rule("footprint.pin1-assembly-marker",
         params={"layer": ASM, "triangle_leg_mm": 0.3, "circle_r_mm": 0.1}),
    Rule("footprint.silk-pin1-dot", params={"sizes": [[0.05, 0.1]]}),
    Rule("footprint.silk-not-on-pads", params={"clearance_mm": 0.1}),
]


def _outline(x1, y1, x2, y2):
    return [{"layer": ASM, "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1], "width": 0.05}
            for a, b in (((x1, y1), (x2, y1)), ((x2, y1), (x2, y2)),
                         ((x2, y2), (x1, y2)), ((x1, y2), (x1, y1)))]


def _fp(pin1_left=True, pin1_y=0.0):
    sign = -1 if pin1_left else 1
    pads = [{"name": "1", "x_mm": 0.8 * sign, "y_mm": pin1_y, "w_mm": 0.3, "h_mm": 0.3,
             "shape": "rect"},
            {"name": "2", "x_mm": -0.8 * sign, "y_mm": pin1_y, "w_mm": 0.3, "h_mm": 0.3,
             "shape": "rect"}]
    return {"primitives": {"tracks": _outline(-1, -0.5, 1, 0.5), "arcs": [], "regions": [],
                           "texts": [], "fills": [],
                           "body_models": [{"has_model": True, "identifier": "M"}]},
            "pads": pads, "text_rows": []}


def _reference():
    ref = _fp()
    ref["primitives"]["regions"] = [{"layer": ASM, "area": 0.045, "x1": -1, "y1": 0.2,
                                     "x2": -0.7, "y2": 0.5,
                                     "shape_mm": [[-1, 0.5], [-0.7, 0.5], [-1, 0.2]]}]
    ref["primitives"]["arcs"] = [
        {"layer": ASM, "xc": -0.6, "yc": 0.1, "r": 0.1, "start": 0, "end": 360, "width": 0.05},
        {"layer": "TopOverlay", "xc": -1.2, "yc": 0.3, "r": 0.05, "start": 0, "end": 360,
         "width": 0.1}]
    ref["text_rows"] = [{"id": "1", "text": ".Designator", "layer": "Mechanical19",
                         "height": 0.5, "stroke_width": 0.05, "multiline": False,
                         "text_kind": 0, "font_name": "Arial", "justification": 5,
                         "x": 0.5 * CORNER[0], "y": 0.5 * CORNER[1],
                         "justified": True, "anchor_x": 0, "anchor_y": 0}]
    ref["primitives"]["texts"] = [{"text": ".Designator", "layer": "Mechanical19", "x": 0,
                                   "y": 0, "size": 0.5, "x1": None, "y1": None, "x2": None,
                                   "y2": None}]
    return ref


def _ops(plan, op):
    return [a for a in plan["actions"] if a["op"] == op]


def test_marks_land_in_the_mirrored_corner_when_pin_1_is_on_the_right():
    plan = plan_footprint(_fp(pin1_left=False), _reference(), RULES, "T")
    tri = _ops(plan, "add_region")[0]
    assert tri["layer"] == ASM
    assert sorted(map(tuple, tri["points"])) == [(0.7, 0.5), (1.0, 0.2), (1.0, 0.5)]
    circle = [a for a in _ops(plan, "add_arc") if a["layer"] == ASM][0]
    assert (circle["x"], circle["y"], circle["r"]) == (0.6, 0.1, 0.1)
    dot = [a for a in _ops(plan, "add_arc") if a["layer"] == "TopOverlay"][0]
    assert (dot["x"], dot["y"]) == (1.2, 0.3)
    assert {s["step"]: s["status"] for s in plan["steps"]} == {
        "designator": "planned", "pin1-assembly": "planned", "silk-dot": "planned"}


def test_the_reference_marks_decide_a_side_pin_1_leaves_open():
    marks = reference_marks(_reference(), ASM)
    assert marks["tie"] == (1, -1)          # marks sit left and TOP
    frame = corner_frame((-1, -0.5, 1, 0.5), (0.8, 0.0), marks["tie"])
    assert (frame.x, frame.y, frame.sx, frame.sy) == (1, 0.5, -1, -1)


def test_designator_takes_the_reference_style_and_goes_first():
    plan = plan_footprint(_fp(), _reference(), RULES, "T")
    assert plan["actions"][0] == {"op": "delete_text", "text": ".Designator"}
    add = plan["actions"][1]
    assert add["op"] == "add_text" and add["layer"] == "Mechanical19"
    assert (add["x"], add["y"], add["size"], add["width"]) == (0.0, 0.0, 0.5, 0.05)
    assert add["single_line"] is True and add["justification"] == "center"


def test_without_a_reference_the_steps_are_manual_not_guessed():
    plan = plan_footprint(_fp(), None, RULES, "T")
    steps = {s["step"]: s for s in plan["steps"]}
    assert steps["designator"]["status"] == "manual"
    assert steps["pin1-assembly"]["status"] == "manual"
    assert steps["silk-dot"]["status"] == "manual"
    assert plan["actions"] == []


def test_a_dot_that_would_sit_on_copper_is_left_for_a_person():
    ref = _reference()
    ref["primitives"]["arcs"][1].update(xc=-0.9, yc=0.0)   # dot hugging pad 1
    target = _fp()
    plan = plan_footprint(target, ref, RULES, "T")
    step = next(s for s in plan["steps"] if s["step"] == "silk-dot")
    assert step["status"] == "manual" and "from a pad" in step["why"]
    assert not [a for a in _ops(plan, "add_arc") if a["layer"] == "TopOverlay"]


def test_a_finished_footprint_plans_nothing():
    ref = _reference()
    plan = plan_footprint(copy.deepcopy(ref), ref, RULES, "R")
    assert plan["actions"] == []
    assert all(s["status"] == "ok" for s in plan["steps"])


def test_a_designator_that_cannot_be_judged_is_left_alone():
    """One centred by hand, on a layer whose name was not read: it is not
    deleted and written again."""
    rules = [Rule("footprint.designator-string", params={"layer": "Top Designator"})]
    plan = plan_footprint(_reference(), _reference(), rules, "R")
    assert plan["actions"] == []
    assert plan["steps"][0]["status"] == "manual" and "left alone" in plan["steps"][0]["why"]


def test_the_rule_gives_the_stroke_width_and_the_stroke_font():
    rules = [Rule("footprint.designator-string", params={
        "layer": "Mechanical19", "font": "stroke", "height_mm": 1.0, "stroke_width_mm": 0.13})]
    act = _ops(plan_footprint(_fp(), _reference(), rules, "T"), "add_text")[0]
    assert act["size"] == 1.0 and act["width"] == 0.13 and "font_name" not in act


def test_symbol_pins_get_descriptions_functions_and_colour_from_the_table():
    pins = [{"id": "a", "designator": "1", "name": "PA0", "description": "", "color": 0},
            {"id": "b", "designator": "2", "name": "VDD", "description": "Supply", "color": 0},
            {"id": "c", "designator": "3", "name": "NC", "description": "", "color": 0}]
    table = [{"number": "1", "name": "PA0", "description": "GPIO port A bit 0",
              "functions": ["USART2_CTS", "TIM2_CH1"]},
             {"number": "2", "name": "VDD", "description": "Digital supply"}]
    rules = [Rule("symbol.pin-description"), Rule("symbol.pin-color", params={"color": 5050912}),
             Rule("symbol.pin-length", params={"length_mil": 300})]
    plan = plan_symbol({"pins": pins}, rules, table, "U")
    rows = {r["id"]: r for r in plan["rows"]}
    assert rows["a"]["description"] == "GPIO port A bit 0"
    assert rows["a"]["functions"] == "USART2_CTS,TIM2_CH1"
    assert "description" not in rows["b"]            # a datasheet text already there stays
    assert rows["b"]["color"] == 5050912 and rows["a"]["?designator"] == "1"
    step = next(s for s in plan["steps"] if s["step"] == "pin-description")
    assert "'3'" in step["why"]                       # no table text for pin 3: named
    assert any(s["step"] == "symbol.pin-length" and s["status"] == "manual"
               for s in plan["steps"])


class _Board:
    """A fake bridge holding one footprint, applying the recipe's writes."""

    def __init__(self, target, reference):
        self.fp = {"T": target, "R": reference}
        self.sent = []

    async def send_command_async(self, command, params, **_kw):
        self.sent.append(command)
        name = params.get("footprint_name") or params.get("component_name")
        snap = self.fp.get(name)
        if command == "library.get_footprint_primitives":
            return copy.deepcopy(snap["primitives"])
        if command == "library.get_pad_geometry":
            return {"pads": copy.deepcopy(snap["pads"])}
        if command == "rows.list_kinds":
            return {"kinds": [{"doc": "pcblib", "kind": "text", "fields": [
                {"name": n, "type": t} for n, t in (
                    ("text", "s"), ("layer", "s"), ("multiline", "b"),
                    ("justification", "i"), ("justified", "b"), ("x", "s"),
                    ("anchor_x", "s"), ("anchor_y", "s"),
                    ("y", "s"), ("height", "s"), ("stroke_width", "s"))]}]}
        if command == "rows.read_rows":
            snap = self._by_scope(params)
            fields = ["id", "text", "layer", "multiline", "justification", "x", "y", "height",
                      "stroke_width", "justified", "anchor_x", "anchor_y"]
            return {"fields": fields,
                    "rows": [[r.get(f) for f in fields] for r in snap["text_rows"]]}
        if command == "library.delete_footprint_primitives":
            assert params["text"] == ".Designator" and params["confirm"] == "true"
            snap["text_rows"] = [r for r in snap["text_rows"]
                                 if r["text"].lower() != ".designator"]
            snap["primitives"]["texts"] = [t for t in snap["primitives"]["texts"]
                                           if t["text"].lower() != ".designator"]
            return {"success": True, "removed": 1}
        if command == "library.add_footprint_text":
            assert params["single_line"] == "true" and params["units"] == "mm"
            assert not params["font_name"]         # a stroke text stays one
            x, y = (float(params[k]) + c * float(params["size"])
                    for k, c in zip(("x", "y"), CORNER))
            snap["text_rows"].append({"id": "9", "text": params["text"], "layer": params["layer"],
                                      "multiline": False, "justification": 5,
                                      "x": x, "y": y, "height": float(params["size"]),
                                      "justified": True, "anchor_x": float(params["x"]),
                                      "anchor_y": float(params["y"])})
            snap["primitives"]["texts"].append({"text": params["text"], "layer": params["layer"],
                                                "x": x, "y": y})
            return {"success": True, "multiline": False, "justification_read": 5,
                    "x_read_mm": x, "y_read_mm": y, "justified": True,
                    "anchor_x_read_mm": float(params["x"]),
                    "anchor_y_read_mm": float(params["y"])}
        if command == "library.add_footprint_regions":
            layer, pts = params["regions"].split(";", 1)
            snap["primitives"]["regions"].append({"layer": layer.split("=")[1], "area": 0.045})
            return {"success": True, "added": 1}
        if command == "library.add_footprint_arc":
            snap["primitives"]["arcs"].append({
                "layer": params["layer"], "xc": float(params["x_center"]),
                "yc": float(params["y_center"]), "r": float(params["radius"]),
                "start": 0, "end": 360, "width": float(params["width"])})
            return {"success": True}
        raise AssertionError(command)

    def _by_scope(self, params):
        return self.fp["R"] if params.get("footprint") == "R" else self.fp["T"]


def _tools(monkeypatch, bridge):
    from eda_agent.tools import library_finish as tool
    monkeypatch.setattr(tool, "get_bridge", lambda: bridge)
    found = {}

    class Mcp:
        def tool(self):
            def keep(fn):
                found[fn.__name__] = fn
                return fn
            return keep

    tool.register_library_finish_tools(Mcp())
    return found


def test_the_tool_dry_runs_then_applies_and_the_gate_passes(monkeypatch, tmp_path):
    from eda_agent.tools import rows as rows_mod
    target = _fp(pin1_left=False)
    target["text_rows"] = [{"id": "3", "text": ".Designator", "layer": "Mechanical11",
                            "multiline": True, "x": 0.2, "y": 0.1}]
    target["primitives"]["texts"] = [{"text": ".Designator", "layer": "Mechanical11",
                                      "x": 0.2, "y": 0.1}]
    bridge = _Board(target, _reference())
    monkeypatch.setattr(rows_mod, "_scope_wire",
                        lambda scope, unit: {"footprint": (scope or {}).get("footprint", "")})
    found = _tools(monkeypatch, bridge)
    rules = [{"id": r.id, "params": r.params} for r in RULES]
    dry = asyncio.run(found["lib_finish_footprint"]("T", reference="R", rules=rules,
                                                    workspace=str(tmp_path)))
    assert dry["dry_run"] and "applied" not in dry and len(dry["plan"]["actions"]) == 5
    assert not [c for c in bridge.sent if not c.startswith(("library.get", "rows."))]
    done = asyncio.run(found["lib_finish_footprint"]("T", reference="R", rules=rules,
                                                     workspace=str(tmp_path), dry_run=False))
    assert done["complete"] is True
    assert [a["action"]["op"] for a in done["applied"]] == [
        "delete_text", "add_text", "add_region", "add_arc", "add_arc"]
    assert done["after"]["verdict"] == "pass", [r for r in done["after"]["results"] if r["status"] != "pass"]
    assert "Not saved" in done["note"]
