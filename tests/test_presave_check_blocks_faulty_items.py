# SPDX-License-Identifier: Apache-2.0
"""lib_presave_check: an item with overlapping pins or pads, or a used item
whose pins moved against the server copy, is BLOCKED before the user is
asked to save it; the SchLib pin reader that gives the server copy reads
Altium's binary pin records."""
from __future__ import annotations

import asyncio
import io
import json
import struct
import zipfile

import pytest

from eda_agent import library_presave as lp
from eda_agent import library_verify as lv
from eda_agent.fileio import altium_schlib as sl
from eda_agent.library_verify import Rule


def _pin(des, x, y, orientation=2, length=300, part=1, name="", hidden=False, mode=0):
    return {"designator": des, "name": name or f"P{des}", "x": x, "y": y,
            "orientation": orientation, "length": length, "part": part, "mode": mode,
            "hidden": hidden}


def _sym(pins, rects=None, texts=None, **more):
    snap = {"pins": pins, "rectangles": rects if rects is not None else [],
            "texts": texts if texts is not None else []}
    snap.update(more)
    return snap


def _run(check, rid, snap, **params):
    return check(Rule(rid, params=params), snap)


# --- overlaps in a symbol ----------------------------------------------------------

def test_a_clean_two_part_symbol_has_no_overlaps():
    pins = [_pin("1", 0, -100), _pin("2", 0, -200), _pin("3", 1000, -100, orientation=0),
            # part 2 draws at the same place as part 1: different parts never overlap
            _pin("4", 0, -100, part=2), _pin("5", 0, -200, part=2)]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(pins))
    assert res["status"] == "pass", res


def test_two_pins_ending_at_one_point_fail():
    pins = [_pin("1", 0, -100), _pin("2", 0, -100, name="GND")]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(pins))
    assert res["status"] == "fail"
    assert res["details"]["hits"][0]["what"] == "pins end at the same point"


def test_a_part_zero_pin_overlaps_a_pin_of_every_part():
    pins = [_pin("1", 0, -100, part=1), _pin("2", 0, -300, part=2),
            _pin("9", 0, -300, part=0, name="VCC")]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(pins))
    assert res["status"] == "fail"
    assert {h["part"] for h in res["details"]["hits"]} == {2}


def test_crossing_and_too_close_pins_fail():
    crossing = [_pin("1", 0, -100, orientation=2, length=300),
                _pin("2", -150, 50, orientation=3, length=300)]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(crossing))
    assert res["status"] == "fail" and res["details"]["hits"][0]["what"] == "pins touch or cross"
    close = [_pin("1", 0, -100), _pin("2", 0, -150)]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(close))
    assert res["status"] == "fail" and "side by side" in res["details"]["hits"][0]["what"]
    assert _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(close),
                min_pitch_mil=50)["status"] == "pass"


def test_pin_end_in_a_rectangle_and_text_on_a_pin_fail():
    pins = [_pin("1", 0, -100)]   # body end 0,-100, electrical end -300,-100
    box = [{"part": 1, "x1": -400, "y1": -200, "x2": -200, "y2": 0}]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(pins, rects=box))
    assert res["status"] == "fail" and res["details"]["hits"][0]["what"] == \
        "pin end inside a rectangle"
    body = [{"part": 1, "x1": 0, "y1": 0, "x2": 1000, "y2": -500}]
    assert _run(lv.check_symbol_overlaps, "symbol.no-overlaps",
                _sym(pins, rects=body))["status"] == "pass"
    label = [{"part": 1, "x": -150, "y": -100, "text": "RF"}]
    res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(pins, texts=label))
    assert res["status"] == "fail" and res["details"]["hits"][0]["what"] == "text on a pin"


def test_graphics_not_read_leave_the_overlap_check_unknown():
    snap = {"pins": [_pin("1", 0, -100)]}
    assert _run(lv.check_symbol_overlaps, "symbol.no-overlaps", snap)["status"] == "unknown"


# --- overlaps in a footprint --------------------------------------------------------

def _pad(name, x, y, w=0.6, h=0.3, layer="Top Layer"):
    return {"name": name, "x_mm": x, "y_mm": y, "w_mm": w, "h_mm": h,
            "shape": "Rectangular", "rotation": 0, "layer": layer}


def test_pads_of_different_names_must_not_overlap():
    ok = {"pads": [_pad("1", -0.5, 0), _pad("2", 0.5, 0)]}
    assert _run(lv.check_footprint_overlaps, "footprint.no-overlaps", ok)["status"] == "pass"
    bad = {"pads": [_pad("1", -0.2, 0), _pad("2", 0.2, 0)]}
    res = _run(lv.check_footprint_overlaps, "footprint.no-overlaps", bad)
    assert res["status"] == "fail" and res["details"]["hits"][0]["pads"] == ["1", "2"]
    other_side = {"pads": [_pad("1", 0, 0), _pad("2", 0, 0, layer="Bottom Layer")]}
    assert _run(lv.check_footprint_overlaps, "footprint.no-overlaps",
                other_side)["status"] == "pass"
    through = {"pads": [_pad("1", 0, 0, layer="Multi-Layer"), _pad("2", 0.1, 0)]}
    assert _run(lv.check_footprint_overlaps, "footprint.no-overlaps",
                through)["status"] == "fail"


def test_one_pad_name_may_overlap_but_not_be_copied():
    epad = {"pads": [_pad("17", 0, 0, 2, 2), _pad("17", 0.5, 0.5, 1, 1)]}
    assert _run(lv.check_footprint_overlaps, "footprint.no-overlaps", epad)["status"] == "pass"
    copied = {"pads": [_pad("3", 0, 0), _pad("3", 0, 0)]}
    res = _run(lv.check_footprint_overlaps, "footprint.no-overlaps", copied)
    assert res["status"] == "fail" and res["details"]["hits"][0]["what"] == \
        "pad copied onto itself"


# --- pins against the server copy ------------------------------------------------------

SERVER = [_pin("1", 0, -100, name="RF_IN"), _pin("2", 1000, -100, orientation=0)]


def _cmp(pins, usage, **server):
    snap = {"pins": pins, "server": {"pins": SERVER, "source": "server revision SYM-1-2",
                                     **server}, "usage": usage}
    return _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged", snap)


def test_unchanged_pins_pass_whatever_the_usage():
    renamed = [dict(SERVER[0], name="RFIN", description="new"), dict(SERVER[1])]
    assert _cmp(renamed, {"state": "unknown"})["status"] == "pass"


def test_a_moved_pin_of_a_used_symbol_fails_and_names_the_projects():
    moved = [dict(SERVER[0], y=-200), dict(SERVER[1])]
    res = _cmp(moved, {"state": "used", "projects": ["modem (design)"]})
    assert res["status"] == "fail"
    assert "modem (design)" in res["message"]
    assert res["details"]["changed"][0]["name"] == "1"


def test_a_moved_pin_of_an_unused_symbol_passes_and_of_unknown_use_stays_open():
    moved = [dict(SERVER[0], orientation=0), dict(SERVER[1])]
    assert _cmp(moved, {"state": "unused", "verdict": "not used"})["status"] == "pass"
    assert _cmp(moved, {"state": "unknown"})["status"] == "unknown"


def test_part_length_hidden_and_missing_pins_count_as_changes():
    for change in ({"part": 2}, {"length": 200}, {"hidden": True}):
        assert _cmp([dict(SERVER[0], **change), SERVER[1]],
                    {"state": "used"})["status"] == "fail"
    res = _cmp([SERVER[0], _pin("3", 1000, -100, orientation=0)], {"state": "used"})
    assert res["details"]["missing"] == ["2"] and res["details"]["added"] == ["3"]


def test_without_a_server_copy_the_check_is_unknown():
    snap = {"pins": SERVER, "server": {"why": "no baseline"}}
    res = _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged", snap)
    assert res["status"] == "unknown" and "no baseline" in res["message"]


def test_sub_10_mil_differences_against_a_fractional_copy_are_unknown():
    nudged = [dict(SERVER[0], x=5), SERVER[1]]
    assert _cmp(nudged, {"state": "used"}, fractions=True)["status"] == "unknown"
    assert _cmp(nudged, {"state": "used"})["status"] == "fail"


def test_pads_against_a_baseline():
    base = [_pad("1", -0.5, 0), _pad("2", 0.5, 0)]
    snap = {"pads": [_pad("1", -0.5, 0), _pad("2", 0.55, 0)],
            "server": {"pads": base, "source": "baseline"}, "usage": {"state": "used"}}
    res = _run(lv.check_used_pads_unchanged, "footprint.used-pads-unchanged", snap)
    assert res["status"] == "fail" and res["details"]["changed"][0]["name"] == "2"


def test_typed_answers_never_pass_the_new_gate_rules():
    for rid in ("symbol.no-overlaps", "symbol.used-pins-unchanged", "footprint.no-overlaps",
                "footprint.used-pads-unchanged"):
        assert rid in lv.AUTOMATIC_ONLY
    assert lv.PRESAVE_ONLY <= lv.AUTOMATIC_ONLY


# --- the binary pin record --------------------------------------------------------------

def _pascal(text: str) -> bytes:
    raw = text.encode("cp1252")
    return bytes([len(raw)]) + raw


def pin_record(des, name, x10, y10, length10, orientation, *, part=1, hidden=False,
               electrical=4, description=""):
    flags = orientation | (0x04 if hidden else 0) | 0x08 | 0x10
    body = (struct.pack("<iBhBBBBB", 2, 0, part, 0, 0, 0, 0, 0) + _pascal(description)
            + bytes([0, electrical, flags]) + struct.pack("<hhhI", length10, x10, y10, 0)
            + _pascal(name) + _pascal(des) + _pascal("") + _pascal("") + _pascal(""))
    return body


def _record(payload: bytes, binary: bool) -> bytes:
    return struct.pack("<I", len(payload) | (0x01000000 if binary else 0)) + payload


def test_a_binary_pin_record_reads_in_mil():
    rec = pin_record("A1", "VDD", -30, 10, 30, 2, part=2, hidden=True, electrical=7,
                     description="Supply")
    pin = sl.parse_binary_pin(rec)
    assert (pin["designator"], pin["name"], pin["x"], pin["y"], pin["length"]) == \
        ("A1", "VDD", -300, 100, 300)
    assert pin["orientation"] == 2 and pin["hidden"] and pin["part"] == 2
    assert pin["electrical"] == "power" and pin["description"] == "Supply"
    with pytest.raises(ValueError):
        sl.parse_binary_pin(rec[:15])


class _FakeOle:
    def __init__(self, streams):
        self.streams = streams

    def listdir(self):
        return [list(k) for k in self.streams]

    def openstream(self, path):
        return io.BytesIO(self.streams[tuple(path)])

    def close(self):
        pass


def test_the_reader_finds_every_pin_of_every_symbol(monkeypatch):
    header = _record(b"|RECORD=1|LibReference=U1|PartCount=3|\x00", False)
    data = (header + _record(pin_record("1", "A", 0, -10, 30, 2), True)
            + _record(b"|RECORD=14|LOCATION.X=0|\x00", False)
            + _record(pin_record("2", "B", 0, -10, 30, 2, part=2), True))
    streams = {("U1", "Data"): data, ("U1", "PinFrac"): b"", ("FileHeader",): b"",
               ("Storage",): b""}
    import olefile
    monkeypatch.setattr(olefile, "isOleFile", lambda p: True)
    monkeypatch.setattr(olefile, "OleFileIO", lambda p: _FakeOle(streams))
    got = sl.read_schlib_pins("x.SchLib")
    assert list(got) == ["U1"]
    assert [p["designator"] for p in got["U1"]["pins"]] == ["1", "2"]
    assert got["U1"]["parts"] == 2 and got["U1"]["fractions"] is True


# --- the server copy and where-used ---------------------------------------------------

def test_item_ids_are_found_in_arguments_and_paths():
    assert lp.find_item("", r"C:\cache\SYM-000132-2.SchLib") == ("SYM-000132", "2")
    assert lp.find_item("pcc-000880") == ("PCC-000880", "")
    assert lp.find_item("LM317") == ("", "")


def test_a_baseline_is_kept_and_not_overwritten(tmp_path):
    first = lp.save_baseline(tmp_path, "symbol", "SYM-000001-1", SERVER)
    assert first["saved"]
    again = lp.save_baseline(tmp_path, "symbol", "SYM-000001-1", [])
    assert not again["saved"]
    assert lp.load_baseline(tmp_path, "symbol", "SYM-000001-1")["pins"] == SERVER
    assert lp.save_baseline(tmp_path, "symbol", "SYM-000001-1", [], replace=True)["saved"]


def test_the_newest_released_revision_is_downloaded_and_read(tmp_path, monkeypatch):
    (tmp_path / "symbols.json").write_text(json.dumps([
        {"id": "a", "name": "SYM-000132-1"}, {"id": "b", "name": "SYM-000132-2"},
        {"id": "c", "name": "SYM-000133-5"}]), "utf-8")
    asked = []

    class Session:
        def read(self, query, variables=None, remember=True):
            asked.append(variables["id"])
            return {"desSymbolById": {"id": variables["id"], "name": "SYM-000132-2",
                                      "dataDownloadUrl": "https://files.example/x"}}

    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as z:
        z.writestr("SYM-000132-2.SchLib", b"OLE")

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(sl, "read_schlib_pins",
                        lambda p: {"TRF": {"pins": SERVER, "parts": 2, "fractions": False}})
    got = lp.fetch_server_symbol(Session(), tmp_path, "SYM-000132",
                                 urlopen=lambda url, timeout: Reply(zipped.getvalue()))
    assert asked == ["b"] and got["pins"] == SERVER
    assert got["source"] == "server revision SYM-000132-2"
    assert (tmp_path / "server-copies" / "SYM-000132-2.SchLib").read_bytes() == b"OLE"
    missing = lp.fetch_server_symbol(Session(), tmp_path, "SYM-000999")
    assert "not in the scanned library" in missing["why"]


def test_usage_states():
    full = {"projects_in_workspace": 3, "projects_not_read": [],
            "component_revisions_unknown": 0, "projects_without_a_bom": ["multi"]}
    used = {"items": [{"used": True, "projects": [{"project": "p", "in_current_design": False}]}],
            "coverage": full}
    assert lp.usage_state(used) == {"state": "used", "projects": ["p (releases only)"],
                                    "verdict": "used in 1 project(s)"}
    unused = {"items": [{"used": False, "verdict": "not used"}], "coverage": full}
    assert lp.usage_state(unused)["state"] == "unused"
    gap = dict(full, projects_not_read=[{"project": "q", "why": "timeout"}])
    assert lp.usage_state({"items": [{"used": False}], "coverage": gap})["state"] == "unknown"


# --- the tool ------------------------------------------------------------------------

def _tools(monkeypatch, bridge):
    from eda_agent.tools import library_presave as tool
    monkeypatch.setattr(tool, "get_bridge", lambda: bridge)
    found = {}

    class Mcp:
        def tool(self):
            def keep(fn):
                found[fn.__name__] = fn
                return fn
            return keep
    tool.register_library_presave_tools(Mcp())
    return tool, found


class SymbolBridge:
    def __init__(self, pins, rects=()):
        self.pins, self.rects = pins, list(rects)

    async def send_command_async(self, command, params, **_kw):
        if command == "rows.list_kinds":
            return {"kinds": [{"doc": "schlib", "kind": k, "fields": []}
                              for k in ("pin", "rectangle", "text")]}
        if command == "rows.read_rows":
            if params["kind"] == "pin":
                keys = ["designator", "name", "x", "y", "length", "orientation", "part",
                        "mode", "hidden", "description", "color"]
                return {"fields": keys, "rows": [[p.get(k, "d" if k == "description" else 0)
                                                  for k in keys] for p in self.pins]}
            if params["kind"] == "rectangle":
                keys = ["part", "mode", "x1", "y1", "x2", "y2"]
                return {"fields": keys, "rows": [[r[k] for k in keys] for r in self.rects]}
            return {"fields": ["part", "mode", "x", "y", "text"], "rows": []}
        raise AssertionError(command)


def test_the_tool_blocks_a_used_symbol_whose_pin_moved(monkeypatch, tmp_path):
    (tmp_path / ".eda").mkdir()
    moved = [dict(SERVER[0], y=-200), dict(SERVER[1])]
    tool, found = _tools(monkeypatch, SymbolBridge(moved))
    lp.save_baseline(tmp_path, "symbol", "SYM-000132-2", SERVER)
    monkeypatch.setattr(tool, "_usage", lambda *a: {"state": "used", "projects": ["modem"]})
    out = asyncio.run(found["lib_presave_check"]("symbol", "TRF", item="SYM-000132-2",
                                                 workspace=str(tmp_path)))
    assert out["ok"] and out["verdict"] == "BLOCKED" and not out["ready"]
    assert any(b.startswith("symbol.used-pins-unchanged") for b in out["blockers"])
    assert out["server"]["source"].startswith("the baseline taken")


def test_the_tool_calls_a_clean_item_ready_only_with_every_must_rule_answered(monkeypatch,
                                                                           tmp_path):
    (tmp_path / ".eda").mkdir()
    tool, found = _tools(monkeypatch, SymbolBridge(SERVER))
    lp.save_baseline(tmp_path, "symbol", "SYM-000132-2", SERVER)
    monkeypatch.setattr(tool, "_usage", lambda *a: {"state": "used", "projects": ["modem"]})
    first = asyncio.run(found["lib_presave_check"]("symbol", "TRF", item="SYM-000132-2",
                                                   workspace=str(tmp_path)))
    checked = {r["rule"]: r["status"] for r in first["results"]}
    assert checked["symbol.used-pins-unchanged"] == "pass"
    assert checked["symbol.no-overlaps"] == "pass"
    if first["gate"] and first["gate"]["missing"]:
        assert first["verdict"] == "BLOCKED"
        answers = {rid: "n/a: test" for rid in first["gate"]["missing"]}
        again = asyncio.run(found["lib_presave_check"](
            "symbol", "TRF", item="SYM-000132-2", workspace=str(tmp_path), answers=answers))
        assert again["verdict"] == "READY", again["blockers"]


def test_the_baseline_tool_keeps_the_pins(monkeypatch, tmp_path):
    (tmp_path / ".eda").mkdir()
    monkeypatch.chdir(tmp_path)
    _tool, found = _tools(monkeypatch, SymbolBridge(SERVER))
    out = asyncio.run(found["lib_presave_baseline"]("symbol", "TRF", item="SYM-000132-2"))
    assert out["ok"] and out["saved"] and out["key"] == "SYM-000132-2"
    kept = lp.load_baseline(tmp_path, "symbol", "SYM-000132-2")
    assert [p["designator"] for p in kept["pins"]] == ["1", "2"]


def test_an_item_the_scanned_library_lacks_is_found_on_the_server(tmp_path, monkeypatch):
    (tmp_path / "symbols.json").write_text("[]", "utf-8")
    pages = {None: ([{"id": "x", "name": "SYM-000100-1"}], "c1"),
             "c1": ([{"id": "y", "name": "SYM-000228-1"}, {"id": "z", "name": "SYM-000228-3"}],
                    None)}
    asked = []

    class Session:
        def read(self, query, variables=None, remember=True):
            if "desSymbolById" in query:
                asked.append(variables["id"])
                return {"desSymbolById": {"name": "SYM-000228-3", "dataDownloadUrl": ""}}
            nodes, after = pages[variables["after"]]
            return {"desLibrary": {"symbols": {
                "nodes": nodes, "pageInfo": {"hasNextPage": after is not None,
                                             "endCursor": after}}}}

    got = lp.fetch_server_symbol(Session(), tmp_path, "SYM-000228",
                                 workspace_url="https://ws.example/")
    assert asked == ["z"]                      # the newest revision, found live
    assert "no download" in got["why"]
    none = lp.fetch_server_symbol(Session(), tmp_path, "SYM-000999",
                                  workspace_url="https://ws.example/")
    assert "nor among the workspace's symbols" in none["why"]


def _qpa_like(orient):
    """A 17-pin PA symbol drawn like a real one: six pins out of the left
    edge, one out of the right, ten GND/EPAD pins 200 mil apart out of the
    bottom, and the body outline. ``orient`` maps left/right/down to the
    form the pins come in."""
    pins = [_pin(d, 300, y, orientation=orient["left"])
            for d, y in (("16", 0), ("14", -100), ("12", -200), ("5", -300), ("6", -400),
                         ("2", -800))]
    pins.append(_pin("9", 2700, -800, orientation=orient["right"]))
    pins += [_pin(d, x, -1300, orientation=orient["down"], name="GND")
             for d, x in zip(("1", "3", "4", "7", "8", "10", "11", "13", "15", "17"),
                             range(600, 2600, 200))]
    body = [{"part": 1, "x1": 300, "y1": -1300, "x2": 2700, "y2": 100}]
    return pins, body


def test_pins_read_in_degrees_are_not_seen_as_overlapping():
    """Live 2026-12-27: the bridge's pin rows give 0/90/180/270; read as the
    0-3 enum, left pins turned into the body and bottom pins sideways (15
    false hits on a clean symbol)."""
    for orient in ({"left": 180, "right": 0, "down": 270}, {"left": 2, "right": 0, "down": 3}):
        pins, body = _qpa_like(orient)
        res = _run(lv.check_symbol_overlaps, "symbol.no-overlaps", _sym(pins, rects=body))
        assert res["status"] == "pass", (orient, res)
    assert [lv.pin_orientation(v) for v in (0, 90, 180, 270, 1, 2, 3, "270", None)] == \
        [0, 1, 2, 3, 1, 2, 3, 3, None]


def test_degrees_now_match_the_enum_of_the_server_file():
    now, _ = _qpa_like({"left": 180, "right": 0, "down": 270})
    server, _ = _qpa_like({"left": 2, "right": 0, "down": 3})
    snap = {"pins": now, "server": {"pins": server, "source": "server"},
            "usage": {"state": "used", "projects": ["p"]}}
    res = _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged", snap)
    assert res["status"] == "pass", res
    turned = [dict(now[0], orientation=0)] + now[1:]
    snap["pins"] = turned
    assert _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged",
                snap)["status"] == "fail"


def test_blank_mode_and_hidden_match_zero_and_false_of_the_server_file():
    """Live 2026-12-27: Altium's pin rows leave mode and hidden blank; the
    .SchLib server copy gives 0 and false. An unchanged used symbol must
    still pass."""
    now, _ = _qpa_like({"left": 180, "right": 0, "down": 270})
    server, _ = _qpa_like({"left": 2, "right": 0, "down": 3})
    now = [dict(p, mode="", hidden="") for p in now]
    server = [dict(p, mode=0, hidden=False) for p in server]
    snap = {"pins": now, "server": {"pins": server, "source": "server"},
            "usage": {"state": "used", "projects": ["p"]}}
    assert _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged",
                snap)["status"] == "pass"
    snap["pins"] = [dict(now[0], hidden="true")] + now[1:]
    assert _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged",
                snap)["status"] == "fail"
    snap["pins"] = [dict(now[0], hidden=1)] + now[1:]
    assert _run(lv.check_used_pins_unchanged, "symbol.used-pins-unchanged",
                snap)["status"] == "fail"
