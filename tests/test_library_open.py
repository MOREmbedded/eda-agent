# SPDX-License-Identifier: Apache-2.0
"""lib_open_library: one call opens libraries and sets the profile's options,
says what did not take, and never claims an option scripts cannot reach."""
from __future__ import annotations

import asyncio

import pytest

from eda_agent.bridge.exceptions import AltiumError
from eda_agent.tools import library_open as lo

HOUSE = {"symbol_units": "mil", "symbol_snap_grid_mil": 100, "symbol_visible_grid_mil": 100,
         "symbol_show_hidden_pins": True, "symbol_show_comment_designator": True,
         "footprint_units": "mm", "footprint_snap_grid_mm": 0.025,
         "footprint_snap_distance_mm": 0.2, "footprint_axis_snap_range_mm": 5}


class Altium:
    """Keeps the options of each open library and answers as the script does."""

    def __init__(self, front: str = "", ignores: tuple[str, ...] = ()):
        self.front, self.ignores = front, ignores
        self.sent: list[tuple[str, str]] = []
        self.options: dict[str, dict] = {}
        self.unknown: set[str] = set()

    async def send_command_async(self, command, params=None, timeout=None):
        params = params or {}
        self.sent.append((command, self.front))
        if command in self.unknown:
            raise AltiumError(f"Unknown library action: {command}")
        if command == "application.set_active_document":
            if "missing" in params["file_path"]:
                raise AltiumError("not loaded")
            self.front = params["file_path"]
            return {"success": True}
        if command == "application.run_process":
            return {"success": True}
        if command == "application.get_active_document":
            return {"file_path": self.front}
        have = self.options.setdefault(self.front, {})
        if command == "generic.set_sch_units":
            have["unit_system"] = "metric" if params["unit"] in ("mm", "cm") else "imperial"
        elif command == "library.show_hidden_pins":
            have["show_hidden_pins"] = params["show"] == "true"
        elif command in ("generic.set_grid", "pcb.set_grids", "pcb.board_options"):
            for key, value in params.items():
                if key not in self.ignores:
                    have[key] = (value == "true" if value in ("true", "false")
                                 else value if value in ("mm", "mil") else float(value))
        else:
            raise AssertionError(command)
        return dict(have)


def run(monkeypatch, altium, profile=None, **arguments):
    monkeypatch.setattr(lo, "get_bridge", lambda: altium)
    monkeypatch.setattr(lo, "_profile_settings", lambda: dict(profile or {}))
    tools = {}

    class Mcp:
        def tool(self):
            return lambda fn: tools.setdefault(fn.__name__, fn)
    lo.register_library_open_tools(Mcp())
    return asyncio.run(tools["lib_open_library"](**arguments))


def test_several_libraries_get_their_options_in_one_call(monkeypatch):
    altium = Altium()
    got = run(monkeypatch, altium, HOUSE, library_paths=["C:/a/S1.SchLib", "C:/a/S2.SchLib",
                                                         "C:/a/F1.PcbLib"])
    assert got["ok"], got
    for sym in ("C:/a/S1.SchLib", "C:/a/S2.SchLib"):
        assert altium.options[sym] == {"unit_system": "imperial", "snap_grid": 100.0,
                                       "snap_grid_on": True, "visible_grid": 100.0,
                                       "visible_grid_on": True, "show_hidden_pins": True}
    pcb = altium.options["C:/a/F1.PcbLib"]
    assert pcb["display_unit"] == pcb["snap_unit"] == "mm"
    assert pcb["snap_x"] * 0.0254 == pytest.approx(0.025, abs=1e-12)
    assert got["libraries"][2]["set"] == {"display_unit": "mm", "snap_unit": "mm",
                                          "snap_grid_mm": 0.025}
    assert altium.front == "C:/a/F1.PcbLib"


def test_options_no_script_can_set_are_listed_never_claimed(monkeypatch):
    got = run(monkeypatch, Altium(), HOUSE, library_paths=["S.SchLib", "F.PcbLib"])
    sym, fp = got["libraries"]
    assert any("Show Comment/Designator" in line for line in sym["by_hand"])
    assert any("Snap Distance: 0.2" in line for line in fp["by_hand"])
    assert any("Axis Snap Range: 5" in line for line in fp["by_hand"])
    assert not {"show_comment_designator", "snap_distance_mm"} & (set(sym["set"]) | set(fp["set"]))


def test_an_option_that_does_not_take_is_named(monkeypatch):
    altium = Altium(ignores=("snap_grid",))
    got = run(monkeypatch, altium, HOUSE, library_paths=["S.SchLib"])
    assert not got["ok"]
    assert got["libraries"][0]["not_set"] == ["snap_grid: wanted 100.0, reads None"]


def test_a_house_that_hides_hidden_pins_gets_them_hidden(monkeypatch):
    altium = Altium()
    got = run(monkeypatch, altium, {"symbol_show_hidden_pins": False}, library_paths=["S.SchLib"])
    assert got["ok"], got
    assert altium.options["S.SchLib"] == {"show_hidden_pins": False}


def test_an_older_script_without_the_command_loses_only_that_option(monkeypatch):
    altium = Altium()
    altium.unknown.add("library.show_hidden_pins")
    got = run(monkeypatch, altium, HOUSE, library_paths=["S.SchLib"])
    only = got["libraries"][0]
    assert not got["ok"] and only["set"]["snap_grid"] == 100.0
    assert len(only["not_set"]) == 1 and "show_hidden_pins" in only["not_set"][0]


def test_a_library_that_cannot_open_gets_no_option_and_the_rest_go_on(monkeypatch):
    altium = Altium(front="C:/board.PcbDoc")
    got = run(monkeypatch, altium, HOUSE, library_paths=["missing.SchLib", "S.SchLib"])
    first, second = got["libraries"]
    assert not first["ok"] and "could not open" in first["reason"]
    assert second["ok"]
    assert "C:/board.PcbDoc" not in altium.options  # nothing written to what was in front


def test_without_paths_the_library_in_front_is_set_and_a_board_is_refused(monkeypatch):
    got = run(monkeypatch, Altium(front="X.SchLib"), HOUSE)
    assert got["ok"] and got["libraries"][0]["library"] == "X.SchLib"
    altium = Altium(front="B.PcbDoc")
    got = run(monkeypatch, altium, HOUSE)
    assert not got["ok"] and "not a library" in got["reason"] and not altium.options


def test_nothing_is_imposed_without_a_profile(monkeypatch):
    altium = Altium()
    got = run(monkeypatch, altium, {}, library_paths=["S.SchLib"])
    assert got["ok"] and "document_settings.json" in got["note"] and not altium.options


def test_settings_of_the_call_win_and_are_checked(monkeypatch):
    altium = Altium()
    got = run(monkeypatch, altium, HOUSE, library_paths=["S.SchLib"],
              settings={"symbol_snap_grid_mil": 50})
    assert got["ok"] and altium.options["S.SchLib"]["snap_grid"] == 50.0
    bad = run(monkeypatch, altium, HOUSE, library_paths=["S.SchLib"],
              settings={"symbol_snap_grid_mil": 0})
    assert not bad["ok"] and "symbol_snap_grid_mil" in bad["reason"]
    bad = run(monkeypatch, altium, HOUSE, library_paths=["S.SchLib"],
              settings={"symbol_grid": 100})
    assert not bad["ok"] and "symbol_grid" in bad["reason"]


def test_a_library_follows_the_document_settings_it_has_none_of_its_own_for():
    ds = {"schematic_units": "mil", "schematic_snap_grid_mil": 50, "pcb_units": "mm"}
    assert lo.options_for("symbol", ds) == {"units": "mil", "snap_grid_mil": 50}
    assert lo.options_for("footprint", ds) == {"units": "mm"}
    assert lo.options_for("symbol", {**ds, "symbol_snap_grid_mil": 100})["snap_grid_mil"] == 100
