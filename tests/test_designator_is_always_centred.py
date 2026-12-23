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


def _snap(**row):
    text_row = {"text": ".Designator", "layer": "Mechanical19", "multiline": False,
                "justification": 5, **row}
    return {"primitives": {"texts": [{"text": ".Designator", "layer": "Mechanical19",
                                      "x": 0, "y": 0}]},
            "text_rows": [text_row]}


RULE = Rule("footprint.designator-string", params={"layer": "Mechanical19"})


def _check(snap):
    return lv.check_designator(RULE, snap)


def test_a_centred_string_passes():
    res = _check(_snap())
    assert res["status"] == "pass" and "center" in res["message"]


@pytest.mark.parametrize("code,name", [(3, "bottom_left"), (0, "none"), (1, "top_left")])
def test_a_string_at_0_0_that_is_not_centred_fails(code, name):
    res = _check(_snap(justification=code))
    assert res["status"] == "fail"
    assert name in res["message"] and "center" in res["message"]


def test_an_unread_justification_is_not_a_pass():
    res = _check(_snap(justification=None))
    assert res["status"] == "unknown" and "justification not read" in res["message"]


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
                                      ("TopOverlay", "Mechanical19", False)])
def test_layer_names(a, b, same):
    assert lv.same_layer(a, b) is same


def test_rows_read_the_justification():
    spec_and_get = (PAS / "RowsPcbLibMore.pas").read_text(encoding="utf-8")
    assert "|justification:i:r" in spec_and_get
    assert "'justification': V := IntToStr(Txt.MultilineTextAutoPosition);" in spec_and_get


def test_the_handler_reads_the_justification_back():
    text = (PAS / "Library.pas").read_text(encoding="utf-8")
    start = re.search(r"^Function Lib_AddFootprintText\b", text, re.M).start()
    end = re.search(r"^Function ", text[start + 10:], re.M).start() + start + 10
    body = text[start:end]
    assert "JustRead := Text.MultilineTextAutoPosition" in body
    assert '"justification_read":' in body


def test_the_verify_snapshot_asks_for_the_justification():
    src = (Path(library.__file__).parent / "library_verify.py").read_text(encoding="utf-8")
    assert "multiline,justification," in src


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
        "x_read_mm": 0, "y_read_mm": 0}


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
    out = asyncio.run(add(text=".Designator", units="mm", layer="M19"))
    assert out.get("ok") is not False and bridge.sent


@pytest.mark.parametrize("reply,problem", [
    ({**GOOD, "justification_read": 3}, "bottom_left"),
    ({**GOOD, "multiline": True}, "FRAME"),
    ({**GOOD, "x_read_mm": -0.4}, "Location X"),
    ({k: v for k, v in GOOD.items() if k != "justification_read"}, "not read back"),
])
def test_what_altium_kept_is_read_back(monkeypatch, reply, problem):
    add, _bridge = _tool(monkeypatch, reply, {"layer": "Mechanical19"})
    out = asyncio.run(add(text=".Designator", units="mm"))
    assert out["ok"] is False
    assert any(problem in p for p in out["designator_problems"])


def test_other_texts_are_untouched(monkeypatch):
    add, bridge = _tool(monkeypatch, {"success": True}, {"layer": "Mechanical19"})
    out = asyncio.run(add(text="NOTE", x=3, y=4, justification="bottom_left"))
    assert out == {"success": True}
    sent = bridge.sent[-1][1]
    assert sent["layer"] == "TopOverlay" and sent["justification"] == "bottom_left"
    assert "single_line" not in sent
