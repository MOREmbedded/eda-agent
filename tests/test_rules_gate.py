# SPDX-License-Identifier: Apache-2.0
"""The library rule gate: edits wait for the rules, the refusal carries
them, edits are tracked until a rule-by-rule check clears them, and the
Stop hook holds the hand-over meanwhile."""
from __future__ import annotations

import json

import pytest

from eda_agent import rules_gate as rg
from eda_agent.library_verify import AUTOMATIC_ONLY


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_AGENT_RULE_GATE", "on")
    monkeypatch.setenv("EDA_AGENT_DESIGN_WORKSPACE", str(tmp_path))
    (tmp_path / ".eda").mkdir()
    rg.reset()
    yield tmp_path
    rg.reset()


@pytest.mark.parametrize("tool,kind", [
    ("lib_add_footprint_pads", "footprint"),
    ("lib_add_symbol_text", "symbol"),
    ("lib_add_pins", "symbol"),
    ("lib_set_mech_layers", "footprint"),
    ("lib_link_3d_model", "model3d"),
    ("lib_create_3d_model", "model3d"),
    ("altium365_create_draft_from_file", "a365-item"),
    ("lib_open_library", None),
    ("altium365_where_used", None),
    ("altium365_scan_where_used", None),
    ("lib_finish_footprint", "footprint"),
    ("lib_finish_symbol", "symbol"),
    ("lib_get_pin_list", None),
    ("lib_check_pcblib", None),
    ("lib_render_footprint", None),
    ("lib_set_active_part", None),
    ("pcb_place_tracks", None),
])
def test_object_kind(tool, kind):
    assert rg.object_kind(tool) == kind


def test_obj_tools_are_gated_only_on_library_scopes():
    assert rg.object_kind("obj_modify", {"scope": "lib_component:U1@2"}) == "symbol"
    assert rg.object_kind("obj_modify", {"scope": "board"}) is None


def test_first_edit_is_refused_with_the_rules_then_allowed(ws):
    with pytest.raises(rg.RulesNotLoaded) as exc:
        rg.before_call("lib_add_footprint_text", {})
    text = str(exc.value)
    assert "RULES_NOT_LOADED" in text and "footprint.designator-string" in text
    assert "text_kind=string" in text  # params travel with the rule
    assert rg.before_call("lib_add_footprint_text", {}) == "footprint"
    # other kinds still need their own rules
    with pytest.raises(rg.RulesNotLoaded):
        rg.before_call("lib_add_symbol_text", {})


def test_loaded_rules_expire(ws, monkeypatch):
    rg.load("symbol")
    assert rg.is_loaded("symbol")
    monkeypatch.setattr(rg, "TTL_S", -1)
    assert not rg.is_loaded("symbol")


def test_gate_off_only_by_env(ws, monkeypatch):
    monkeypatch.setenv("EDA_AGENT_RULE_GATE", "off")
    assert rg.before_call("lib_add_footprint_text", {}) is None


def test_edit_tracked_until_every_must_rule_is_answered(ws):
    rg.load("footprint")
    kind = rg.before_call("lib_add_footprint_pads", {})
    rg.after_call(kind, "lib_add_footprint_pads")
    code, msg = rg.stop_check({}, ws)
    assert code == 2 and "footprint" in msg
    # stop hook never loops
    assert rg.stop_check({"stop_hook_active": True}, ws)[0] == 0

    must = [r["id"] for r in rg.rules_for("footprint", ws) if r["severity"] == "must"
            and r["id"] not in AUTOMATIC_ONLY]
    machine = {rid: "pass" for rid in AUTOMATIC_ONLY if rid.startswith("footprint.")}
    partial = rg.check_results("footprint", "PCC-1", {must[0]: "pass"}, ws, machine=machine)
    assert not partial["ok"] and partial["missing"]
    failed = rg.check_results("footprint", "PCC-1",
                              {**{m: "pass" for m in must}, must[0]: "fail: overlap"}, ws,
                              machine=machine)
    assert not failed["ok"] and must[0] in failed["failed"]
    bare_na = rg.check_results("footprint", "PCC-1",
                               {**{m: "pass" for m in must}, must[0]: "n/a"}, ws,
                               machine=machine)
    assert not bare_na["ok"]
    good = rg.check_results("footprint", "PCC-1",
                            {**{m: "pass" for m in must}, must[0]: "n/a: no pegs"}, ws,
                            machine=machine)
    assert good["ok"]
    assert rg.stop_check({}, ws) == (0, "")
    state = json.loads((ws / ".eda" / "rules-gate.json").read_text())
    assert state["verified"][-1]["item"] == "PCC-1"


def test_a_typed_pass_never_clears_the_designator_rule(ws):
    """The .Designator went out left-bottom justified three times with the
    rule answered "pass" by hand; only lib_verify_item may pass it."""
    must = [r["id"] for r in rg.rules_for("footprint", ws) if r["severity"] == "must"]
    assert "footprint.designator-string" in must
    typed = rg.check_results("footprint", "PCC-2", {m: "pass" for m in must}, ws)
    assert not typed["ok"]
    assert "footprint.designator-string" in typed["needs_automatic_check"]
    assert "footprint.designator-string" in typed["typed_answers_ignored"]
    assert "lib_verify_item" in typed["next"]


def test_a_typed_pass_never_clears_the_presave_rules(ws):
    """Pins of a used symbol, overlaps: only lib_presave_check passes them,
    and the gate says so."""
    must = [r["id"] for r in rg.rules_for("symbol", ws) if r["severity"] == "must"]
    assert {"symbol.no-overlaps", "symbol.used-pins-unchanged"} <= set(must)
    typed = rg.check_results("symbol", "SYM-2", {m: "pass" for m in must}, ws)
    assert not typed["ok"]
    assert {"symbol.no-overlaps", "symbol.used-pins-unchanged"} <= \
        set(typed["needs_automatic_check"])
    assert "lib_presave_check" in typed["next"]


def test_an_automatic_fail_beats_a_typed_pass(ws):
    must = [r["id"] for r in rg.rules_for("footprint", ws) if r["severity"] == "must"]
    out = rg.check_results(
        "footprint", "PCC-3", {m: "pass" for m in must}, ws,
        machine={"footprint.designator-string": "fail: justification is bottom_left"})
    assert not out["ok"]
    assert out["failed"] == {"footprint.designator-string": "fail: justification is bottom_left"}


def test_client_rule_reaches_the_refusal(ws):
    skill = ws / ".eda-agent" / "skills" / "house"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: house\ndescription: house rules\nmetadata:\n"
        "  category: library\n  scope: client\n---\nBody\n", encoding="utf-8")
    (skill / "rules.yaml").write_text(
        "schema: eda-agent/skill-rules/v1\nrules:\n"
        "  - id: footprint.designator-string\n    applies_to: footprint\n"
        "    severity: must\n    rule: House designator rule on layer 19\n"
        "    params: {layer: Mechanical 19}\n", encoding="utf-8")
    with pytest.raises(rg.RulesNotLoaded) as exc:
        rg.before_call("lib_add_footprint_text", {})
    assert "House designator rule" in str(exc.value)
    assert "layer=Mechanical 19" in str(exc.value)


def test_server_refuses_through_call_tool(ws):
    import asyncio

    from eda_agent.server import mcp

    async def go():
        return await mcp.call_tool("lib_add_footprint_text", {"text": "x"})

    with pytest.raises(Exception) as exc:
        asyncio.run(go())
    assert "RULES_NOT_LOADED" in str(exc.value)


def test_lib_get_rules_tool_loads(ws):
    import asyncio

    from eda_agent.server import mcp

    asyncio.run(mcp.call_tool("lib_get_rules", {"applies_to": "symbol"}))
    assert rg.is_loaded("symbol")


def test_a_new_item_waits_until_the_library_was_asked(ws):
    rg.load("symbol")
    with pytest.raises(rg.PlanFirst, match="lib_plan_part"):
        rg.before_call("lib_create_symbol", {})
    # an edit of an existing item needs no plan
    assert rg.before_call("lib_add_pins", {}) == "symbol"
    assert rg.before_call("lib_plan_part", {"mpn": "X"}) is None
    rg.after_call(None, "lib_plan_part")
    assert rg.before_call("lib_create_symbol", {}) == "symbol"


@pytest.mark.parametrize("planner", sorted(rg.PLANNERS))
def test_each_planner_opens_the_gate(ws, planner):
    rg.load("footprint")
    rg.after_call(None, planner)
    assert rg.before_call("lib_create_footprint", {}) == "footprint"


def test_one_refusal_carries_the_rules_and_the_plan(ws):
    with pytest.raises(rg.RulesNotLoaded) as exc:
        rg.before_call("lib_create_footprint", {})
    assert "RULES_NOT_LOADED" in str(exc.value) and "PLAN_FIRST" in str(exc.value)
    with pytest.raises(rg.RulesNotLoaded) as exc:
        rg.before_call("lib_add_symbol_text", {})
    assert "PLAN_FIRST" not in str(exc.value)


def test_a_preview_needs_no_plan_and_the_send_does(ws):
    rg.load("a365-item")
    assert rg.before_call("altium365_create_draft_from_file", {"name": "x"}) == "a365-item"
    with pytest.raises(rg.PlanFirst):
        rg.before_call("altium365_create_draft_from_file", {"name": "x", "confirm": True})


def test_a_plan_expires_with_the_rules(ws, monkeypatch):
    rg.after_call(None, "lib_plan_part")
    assert not rg.needs_plan("lib_create_symbol")
    monkeypatch.setattr(rg, "TTL_S", -1)
    assert rg.needs_plan("lib_create_symbol")


def test_every_gated_name_is_a_real_tool():
    from eda_agent.server import ensure_tools, mcp
    ensure_tools()
    names = set(mcp._tool_manager._tools)
    assert rg.PLANNERS <= names and rg._NEW_ITEM <= names


def test_every_tool_a_generic_rule_names_exists():
    import re
    from pathlib import Path

    from eda_agent.server import ensure_tools, mcp
    ensure_tools()
    names = set(mcp._tool_manager._tools)
    root = Path(__file__).resolve().parents[1] / "skills"
    for file in [*root.glob("*/rules.yaml"), *root.glob("*/SKILL.md")]:
        told = set(re.findall(r"\b(?:altium365|lib|part|obj|sch|pcb|app)_[a-z0-9_]*[a-z0-9]\b",
                              file.read_text("utf-8")))
        assert told <= names | {"lib_component", "sch_to_pcb"}, (file.name, told - names)
