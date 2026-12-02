# SPDX-License-Identifier: Apache-2.0
"""Altium's own MCP server, reached from eda-agent: finding its connectors
in the AI clients' configuration files, sorting its tools into reads and
writes, and whole calls through a stand-in bridge (fake_altium) that names
and annotates its tools the way Altium's tool reference does."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from eda_agent.altium_mcp import client as native
from eda_agent.altium_mcp import discover as disc
from eda_agent.altium_mcp.policy import DESTRUCTIVE, READ, WRITE, classify, is_experimental

FAKE = Path(__file__).resolve().parent / "fake_altium" / "ad_mcp_bridge.py"


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {"APPDATA": str(tmp_path / "Roaming"), "LOCALAPPDATA": str(tmp_path / "Local"),
           "PROGRAMDATA": str(tmp_path / "ProgramData")}
    env.update(extra)
    return env


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def _fake_entry(**extra) -> dict:
    return {"command": sys.executable, "args": [str(FAKE)], **extra}


# --- discovery --------------------------------------------------------------

def test_nothing_configured_finds_nothing(tmp_path):
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert found.connectors == [] and not found.disabled
    assert str(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json") in found.searched


def test_claude_desktop_profile_build_and_both_connectors(tmp_path):
    # The per-profile build keeps its config under Claude-Data\<profile>\,
    # not %APPDATA%\Claude; that is where this PC's Claude Desktop lives.
    _write(tmp_path / "Local" / "Claude-Data" / "claude_abc" / "claude_desktop_config.json",
           {"mcpServers": {
               "Altium Designer MCP": _fake_entry(),
               "SCH Library": _fake_entry(args=[str(FAKE), "--library"]),
           }})
    found = disc.discover(_env(tmp_path), home=tmp_path)
    kinds = {c.name: c.kind for c in found.connectors}
    assert kinds == {"Altium Designer MCP": disc.DESIGN, "SCH Library": disc.LIBRARY}


def test_a_third_party_altium_server_is_ignored_with_a_reason(tmp_path):
    _write(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json",
           {"mcpServers": {"altium-copilot": {
               "command": str(tmp_path / "Local" / "altium-copilot" / "altium-copilot.exe"),
               "args": []}}})
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert found.connectors == []
    assert [i["name"] for i in found.ignored] == ["altium-copilot"]
    assert "not Altium's MCP Server extension" in found.ignored[0]["reason"]


def test_a_bridge_inside_an_altium_folder_counts_whatever_its_name(tmp_path):
    _write(tmp_path / ".claude.json", {"projects": {"D:/w": {"mcpServers": {"ad": {
        "command": r"C:\ProgramData\Altium\Extensions\McpServer\ad-mcp-bridge.exe"}}}}})
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert [c.name for c in found.connectors] == ["ad"]
    assert found.connectors[0].kind == disc.UNKNOWN


def test_vscode_http_and_codex_toml(tmp_path):
    _write(tmp_path / "Roaming" / "Code" / "User" / "mcp.json", {"servers": {
        "altium-designer-mcp": {"type": "http", "url": "http://127.0.0.1:5123/mcp",
                                "headers": {"Authorization": "Bearer secret"}}}})
    _write(tmp_path / ".codex" / "config.toml",
           '[mcp_servers.sch_library]\ncommand = "bridge.exe"\nargs = ["--lib"]\n')
    found = disc.discover(_env(tmp_path), home=tmp_path)
    by = {c.name: c for c in found.connectors}
    assert by["altium-designer-mcp"].transport == "http"
    assert by["altium-designer-mcp"].kind == disc.DESIGN
    assert by["sch_library"].kind == disc.LIBRARY
    # Header values can be tokens: only their names are shown.
    shown = json.dumps(found.describe())
    assert "secret" not in shown and "Authorization" in shown


def test_the_same_connector_in_two_clients_is_one_connector(tmp_path):
    entry = {"Altium Designer MCP": _fake_entry()}
    a = _write(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json", {"mcpServers": entry})
    b = _write(tmp_path / ".claude.json", {"mcpServers": entry})
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert len(found.connectors) == 1
    assert found.connectors[0].sources == [str(a), str(b)]


def test_explicit_config_trusts_every_entry_and_instance_is_pinned(tmp_path):
    cfg = _write(tmp_path / "block.json", {"mcpServers": {"whatever": _fake_entry()}})
    found = disc.discover(_env(tmp_path, EDA_AGENT_ALTIUM_MCP_CONFIG=str(cfg),
                               EDA_AGENT_ALTIUM_MCP_INSTANCE="X2-7"), home=tmp_path)
    assert found.connectors[0].args[-2:] == ["--instance-id", "X2-7"]


def test_switched_off_and_broken_files(tmp_path):
    _write(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json", "{not json")
    assert disc.discover(_env(tmp_path, EDA_AGENT_ALTIUM_MCP="off"), home=tmp_path).disabled
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert found.connectors == [] and "not readable" in found.problems[0]


def test_extension_registry_says_whether_it_is_installed(tmp_path):
    ext = tmp_path / "ProgramData" / "Altium" / "Altium Designer {X}" / "Extensions"
    _write(ext / "ExtensionsRegistry.xml", '<Extensions><Extension Name="Draftsman"/></Extensions>')
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert found.extension["installed_in"] == [] and len(found.extension["not_in"]) == 1
    _write(ext / "ExtensionsRegistry.xml", '<Extensions><Extension Name="MCP Server"/></Extensions>')
    found = disc.discover(_env(tmp_path), home=tmp_path)
    assert len(found.extension["installed_in"]) == 1


# --- policy -----------------------------------------------------------------

@pytest.mark.parametrize("name,cls", [
    ("ad_design_project_list", READ), ("ad_design_projectvariant_list", READ),
    ("ad_schematic_summary_details", READ), ("ad_schematic_script_run", READ),
    ("ad_schematic_screenshot_capture", READ), ("ad_schematic_erc_run", READ),
    ("ad_schematic_erc_list", READ), ("ad_schematic_erc_details", READ),
    ("ad_schematic_object_highlight", READ), ("ad_design_projecthistory_details", READ),
    ("ad_library_symbol_find", READ), ("ad_library_symbolpinout_details", READ),
    ("ad_schematic_part_resolve", READ), ("ad_schematic_sheet_verify", READ),
    ("switch_altium_instance", READ),
    ("ad_library_symbol_create", WRITE), ("ad_collaboration_commentthread_create", WRITE),
    ("ad_collaboration_commentthread_resolve", WRITE), ("ad_collaboration_comment_edit", WRITE),
    ("ad_schematic_component_place", WRITE), ("ad_schematic_wire_create", WRITE),
    ("ad_collaboration_comment_delete", DESTRUCTIVE), ("ad_schematic_sheet_clear", DESTRUCTIVE),
    ("ad_schematic_wiring_delete", DESTRUCTIVE),
    ("ad_something_new", WRITE),
])
def test_names_classify_like_the_tool_reference(name, cls):
    assert classify(name) == cls


def test_annotations_win_over_the_name():
    assert classify("ad_something_new", {"readOnlyHint": True}) == READ
    assert classify("ad_schematic_erc_list", {"readOnlyHint": False,
                                              "destructiveHint": True}) == DESTRUCTIVE
    assert classify("ad_x_delete", {"readOnlyHint": False, "destructiveHint": False}) == WRITE


def test_experimental_tools():
    assert is_experimental("ad_schematic_component_place")
    assert is_experimental("ad_schematic_sheet_details")
    assert not is_experimental("ad_schematic_summary_details")


# --- whole calls through the stand-in bridge -------------------------------

@pytest.fixture
def configured(tmp_path, monkeypatch):
    """A Claude Desktop config naming the fake bridge, and eda-agent's
    discovery pointed at this tmp home."""
    state = tmp_path / "calls.jsonl"
    _write(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json",
           {"mcpServers": {"Altium Designer MCP": _fake_entry(
               env={"FAKE_ALTIUM_STATE": str(state)})}})
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("EDA_AGENT_READONLY", raising=False)
    monkeypatch.delenv("EDA_AGENT_ALTIUM_MCP_CONFIG", raising=False)
    monkeypatch.setenv("TMP", str(tmp_path))
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    native._TOOLS.clear()
    yield state
    native._TOOLS.clear()


@pytest.fixture
def tools():
    from eda_agent.tools.altium_mcp import register_altium_mcp_tools

    class Capture:
        def __init__(self):
            self.fns = {}

        def tool(self, *a, **k):
            def deco(fn):
                self.fns[fn.__name__] = fn
                return fn
            return deco

    cap = Capture()
    register_altium_mcp_tools(cap)
    return cap.fns


def _calls(state: Path) -> list[dict]:
    if not state.exists():
        return []
    return [json.loads(line) for line in state.read_text().splitlines()]


async def test_status_without_any_connector_gives_setup_and_fallbacks(tmp_path, monkeypatch, tools):
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("EDA_AGENT_ALTIUM_MCP_CONFIG", raising=False)
    out = await tools["altium_mcp_status"]()
    assert out["ok"] is False and out["available"] is False
    assert "not found" in out["reason"]
    assert any("Extensions and Updates" in s for s in out["setup"])
    assert out["fallback_tools"]["ad_schematic_erc_run"] == ["proj_compile",
                                                              "proj_get_erc_violations"]
    call = await tools["altium_mcp_call"]("ad_schematic_erc_list")
    assert call["ok"] is False and call["fallback_tools"] == ["proj_get_erc_violations"]


async def test_status_tools_and_a_read(configured, tools):
    try:
        status = await tools["altium_mcp_status"]()
        assert status["ok"] and status["reachable"], status
        state = status["connectors"]["Altium Designer MCP"]
        assert state["tools"] == 6 and state["server"]["name"] == "Altium Designer MCP"

        listed = await tools["altium_mcp_tools"]()
        by = {t["name"]: t for t in listed["tools"]}
        assert by["ad_design_project_list"]["class"] == READ
        assert by["ad_collaboration_commentthread_delete"]["class"] == DESTRUCTIVE
        assert by["ad_schematic_summary_details"]["fallback_tools"][0] == "proj_get_hierarchy"

        got = await tools["altium_mcp_call"]("ad_schematic_summary_details")
        assert got["ok"] and got["result"]["components"] == 42, got
        got = await tools["altium_mcp_call"]("ad_schematic_summary_details",
                                             {"revision": "r7"})
        assert got["result"]["source"] == "r7"
        # One bridge process served every request: the session was reused.
        argvs = {json.dumps(c["argv"]) for c in _calls(configured)}
        assert len(_calls(configured)) == 2 and len(argvs) == 1
    finally:
        await native.shutdown()


async def test_a_write_needs_confirm_and_readonly_refuses_it(configured, tools, monkeypatch):
    try:
        prev = await tools["altium_mcp_call"]("ad_collaboration_commentthread_create",
                                              {"target": "R31", "text": "check"})
        assert prev["sent"] is False and prev["class"] == WRITE
        gone = await tools["altium_mcp_call"]("ad_collaboration_commentthread_delete",
                                              {"thread": "T-1"})
        assert gone["sent"] is False and "cannot be undone" in gone["note"]
        assert _calls(configured) == []

        monkeypatch.setenv("EDA_AGENT_READONLY", "1")
        refused = await tools["altium_mcp_call"]("ad_collaboration_commentthread_create",
                                                 {"target": "R31", "text": "x"}, confirm=True)
        assert refused["ok"] is False and "EDA_AGENT_READONLY" in refused["reason"]
        assert _calls(configured) == []

        monkeypatch.delenv("EDA_AGENT_READONLY")
        sent = await tools["altium_mcp_call"]("ad_collaboration_commentthread_create",
                                              {"target": "R31", "text": "check"}, confirm=True)
        assert sent["ok"] and sent["result"] == {"thread": "T-1"}
        assert [c["tool"] for c in _calls(configured)] == ["ad_collaboration_commentthread_create"]
    finally:
        await native.shutdown()


async def test_altiums_error_comes_back_as_the_reason_with_fallbacks(configured, tools,
                                                                     tmp_path):
    cfg = tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json"
    data = json.loads(cfg.read_text())
    data["mcpServers"]["Altium Designer MCP"]["env"]["FAKE_ALTIUM_DOWN"] = "1"
    cfg.write_text(json.dumps(data))
    try:
        got = await tools["altium_mcp_call"]("ad_design_project_list")
        assert got["ok"] is False and "not running" in got["reason"]
        assert got["fallback_tools"] == ["app_list_documents", "app_get_project_files"]
    finally:
        await native.shutdown()


async def test_unknown_tool_and_a_screenshot_lands_in_a_file(configured, tools):
    try:
        got = await tools["altium_mcp_call"]("ad_no_such_tool")
        assert got["ok"] is False and "no tool" in got["reason"]
        assert "ad_design_project_list" in got["known_tools"]
        shot = await tools["altium_mcp_call"]("ad_schematic_screenshot_capture",
                                              {"sheet": "Power.SchDoc"})
        path = Path(shot["result"]["image"])
        assert path.read_bytes().startswith(b"\x89PNG")
    finally:
        await native.shutdown()


async def test_a_connector_that_cannot_start_is_reported_not_raised(tmp_path, monkeypatch, tools):
    _write(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json",
           {"mcpServers": {"Altium Designer MCP": {
               "command": str(tmp_path / "missing-bridge.exe")}}})
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("EDA_AGENT_ALTIUM_MCP_CONFIG", raising=False)
    native._TOOLS.clear()
    try:
        status = await tools["altium_mcp_status"]()
        assert status["ok"] is False and status["reachable"] is False
        assert status["connectors"]["Altium Designer MCP"]["reason"]
        assert "proj_compile" in status["fallback_tools"]["ad_schematic_erc_run"]
    finally:
        await native.shutdown()
