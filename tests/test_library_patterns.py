# SPDX-License-Identifier: Apache-2.0
"""Library patterns: learning a scanned library's conventions and planning
a new part from them, on a small made-up library."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from eda_agent import library_patterns as lp


def _part(name, mpn, maker, kind, desc, symbol, footprints, params=None,
          folder="Components/Draft", comment=None):
    return {"name": name, "comment": mpn if comment is None else comment,
            "description": desc, "folder": folder, "generic": False, "type": kind,
            "lifecycle": "Draft", "symbols": [symbol], "footprints": footprints,
            "manufacturer_parts": [{"manufacturer": maker, "mpn": mpn, "priority": 0}],
            "parameters": {"Manufacturer Part Number": mpn, "Manufacturer": maker,
                           **(params or {})}}


def _library_dir(tmp_path: Path) -> Path:
    ind = [("10N", "10 nH"), ("12N", "12 nH"), ("15N", "15 nH")]
    parts = [_part(f"CMP-0000000{i}-1", f"0603XX-{code}XGRW", "Coilmaker", "Inductor",
                   f"IND, RF, {value}, 2%, 1 A, 0603", "SYM-000115-2",
                   ["PCC-000815-2", "PCC-000816-2"],
                   {"Inductance": value, "Tolerance": "2%", "Current Rating": "1 A",
                    "Case Code (Imperial)": "0603"})
             for i, (code, value) in enumerate(ind)]
    parts += [
        _part("CMP-00000010-1", "AB1234-AND", "Logic Co", "Integrated Circuit",
              "IC, GATE, AND, SOT-23-5", "SYM-000200-1", ["PCC-000300-1"],
              {"Package / Case": "SOT-23-5"}),
        _part("CMP-00000011-1", "AB1234-OR", "Logic Co", "Integrated Circuit",
              "IC, GATE, OR, SOT-23-5", "SYM-000201-1", ["PCC-000300-1"],
              {"Package / Case": "SOT-23-5"}),
        _part("CMP-00000012-1", "AB1234-XOR", "Logic Co", "Integrated Circuit",
              "IC, GATE, XOR, SOT-23-5", "SYM-000202-1", ["PCC-000300-1"],
              {"Package / Case": "SOT-23-5"}),
        {"name": "CMP-02-000001-1", "comment": "CAP-0402-50V-10%-X7R-100nF",
         "description": "generic", "folder": "Components (Generics-RLC)/Generic Capacitor",
         "generic": True, "type": "Capacitor", "symbols": ["SYM-000004-4"],
         "footprints": ["PCC-000015-2"], "manufacturer_parts": [], "parameters": {}},
    ]
    symbols = [{"name": "SYM-000115-1", "comment": "OLD", "description": "old"},
               {"name": "SYM-000115-2", "comment": "IND", "description": "inductor",
                "folder": {"path": "Models/Symbols"}},
               {"name": "SYM-000200-1", "comment": "AND", "description": ""},
               {"name": "SYM-000999-1", "comment": "UNUSED", "description": ""}]
    footprints = [{"name": "PCC-000815-2", "comment": "INDC1608X09N",
                   "description": "Chip Inductor, 0603, IPC Medium Density"},
                  {"name": "PCC-000816-2", "comment": "INDC1608X09L",
                   "description": "Chip Inductor, 0603, IPC High Density"},
                  {"name": "PCC-000300-1", "comment": "SOT95P280X145-5N",
                   "description": "SOT23, 5-Leads"},
                  {"name": "PCC-000400-1", "comment": "QFN50P400X400X90-25N",
                   "description": "QFN24 4x4 mm"}]
    db = tmp_path / "db"
    db.mkdir()
    (db / "a365_components.json").write_text(json.dumps(parts), "utf-8")
    (db / "a365_symbols.json").write_text(json.dumps(symbols), "utf-8")
    (db / "a365_footprints.json").write_text(json.dumps(footprints), "utf-8")
    (db / "a365_models3d.json").write_text(json.dumps({"items": [{"name": "A3D-1"}]}), "utf-8")
    return db


@pytest.fixture()
def library(tmp_path):
    return lp.load_library(_library_dir(tmp_path))


def test_bare_mpn_drops_packaging_suffixes():
    assert lp.bare_mpn("qpa9903-tr") == "QPA9903"
    assert lp.bare_mpn("ADRF6755ACPZ/R7") == "ADRF6755ACPZ"
    assert lp.bare_mpn("ABC") == "ABC"


def test_similarity_sees_a_changed_value_code():
    assert lp.mpn_similarity("600S2R0BT250XT", "600S2R4BT250XT") > 0.9
    assert lp.mpn_similarity("ABCD1", "WXYZ1") == 0.0
    # a long differing middle does not count the suffix
    assert lp.mpn_similarity("STM32F4AAAAAT6", "STM32F7BBBBBT6") < 0.6


def test_loading_keeps_the_newest_revision_and_both_file_names(library, tmp_path):
    assert library.symbols["SYM-000115"]["comment"] == "IND"
    assert library.symbols["SYM-000115"]["folder"] == "Models/Symbols"
    assert len(library.engineered) == 6
    assert library.models3d == [{"name": "A3D-1"}]
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "components.json").write_text("[]", "utf-8")
    assert lp.load_library(plain).components == []
    with pytest.raises(FileNotFoundError):
        lp.load_library(tmp_path / "missing")


def test_learning_finds_grammar_parameters_families_and_sharing(library):
    p = lp.learn_patterns(library)
    ind = p["types"]["Inductor"]
    assert ind["description_grammar"][0]["pattern"] == (
        "IND, RF, {Inductance}, {Tolerance}, {Current Rating}, {Case Code (Imperial)}")
    assert {"Inductance", "Tolerance", "Current Rating"} <= set(ind["minimum_parameters"])
    assert ind["package_footprints"]["0603"] == {"PCC-000815": 3, "PCC-000816": 3}
    stems = {f["stem"]: f for f in p["families"]}
    assert stems["0603XX-1"]["members"] == 3
    assert stems["0603XX-1"]["symbols"] == {"SYM-000115": 3}
    assert stems["AB1234-"]["members"] == 3
    assert p["counts"]["unused_symbols"] == 1  # SYM-000999
    assert p["comment_style"] == {"mpn": 6}
    assert p["shared_footprints"][0]["footprint"] in ("PCC-000815", "PCC-000816", "PCC-000300")


def test_plan_reports_an_existing_part_first(library):
    plan = lp.plan_part(library, "0603XX-12NXGRW-TR")
    assert plan["verdict"].startswith("exists")
    assert plan["exists"][0]["name"] == "CMP-00000001-1"


def test_plan_reuses_the_family_symbol_footprints_and_drafts_the_description(library):
    plan = lp.plan_part(library, "0603XX-33NXGRW", manufacturer="Coilmaker",
                        parameters={"Inductance": "33 nH"})
    assert plan["verdict"].startswith("family")
    prop = plan["proposal"]
    assert prop["type"]["value"] == "Inductor"
    assert prop["symbol"]["action"] == "reuse" and prop["symbol"]["symbol"] == "SYM-000115"
    assert prop["symbol"]["confidence"] == "high"
    assert prop["footprint"]["action"] == "reuse"
    assert [f["footprint"] for f in prop["footprint"]["footprints"]] == [
        "PCC-000815", "PCC-000816"]
    assert prop["description"]["value"] == "IND, RF, 33 nH, {Tolerance}, {Current Rating}, 0603"
    assert prop["comment"]["value"] == "0603XX-33NXGRW"
    assert "Manufacturer" not in prop["parameters"]["missing"]
    assert "Tolerance" in prop["parameters"]["missing"]


def test_plan_does_not_reuse_a_symbol_the_family_does_not_agree_on(library):
    plan = lp.plan_part(library, "AB1234-NAND", manufacturer="Logic Co")
    assert plan["proposal"]["symbol"]["action"] == "check"
    assert plan["proposal"]["symbol"]["confidence"] == "low"
    assert plan["proposal"]["footprint"]["action"] == "reuse"


def test_plan_for_an_unknown_part_offers_footprints_by_package(library):
    plan = lp.plan_part(library, "ZZTOP-1", package="QFN24")
    assert plan["verdict"].startswith("new")
    fp = plan["proposal"]["footprint"]
    assert fp["action"] == "check"
    assert fp["candidates"][0]["footprint"] == "PCC-000400"
    with pytest.raises(ValueError):
        lp.plan_part(library, "  ")


def test_report_is_written(library, tmp_path):
    written = lp.write_patterns(lp.learn_patterns(library), tmp_path / "out")
    assert Path(written["json"]).is_file()
    text = Path(written["markdown"]).read_text("utf-8")
    assert "# Library patterns" in text and "### Inductor (3 parts)" in text


def test_tools_answer_from_a_database_folder(tmp_path):
    from eda_agent.tools import library_patterns as tools

    found = {}

    class Mcp:
        def tool(self):
            def keep(fn):
                found[fn.__name__] = fn
                return fn
            return keep

    tools.register_library_pattern_tools(Mcp())
    db = _library_dir(tmp_path)
    learned = asyncio.run(found["lib_learn_patterns"](database_dir=str(db)))
    assert learned["ok"] and (db / "patterns.md").is_file()
    plan = asyncio.run(found["lib_plan_part"]("0603XX-33NXGRW", database_dir=str(db)))
    assert plan["ok"] and plan["proposal"]["symbol"]["symbol"] == "SYM-000115"
    missing = asyncio.run(found["lib_plan_part"]("X", database_dir=str(tmp_path / "none")))
    assert missing["ok"] is False


def test_package_key_folds_metric_suffixes():
    assert lp.package_key("0402 (1005 Metric)") == "0402"
    assert lp.package_key("SOT-23-5") == "SOT23"
    assert lp.package_key("Odd") == "ODD"


def test_batch_sorts_parts_into_work_order_and_skips_repeats(library):
    batch = lp.plan_batch(library, [
        {"mpn": "ZZTOP-1", "package": "QFN24"},
        {"mpn": "0603XX-33NXGRW", "refdes": "L1, L2"},
        {"mpn": "0603XX-33NXGRW-TR"},
        {"mpn": "0603XX-12NXGRW"},
        {"mpn": "AB1234-NAND"},
        {"mpn": ""}])
    assert [p["work"] for p in batch["plans"]] == ["exists", "component only", "check", "check"]
    assert batch["counts"] == {"exists": 1, "component only": 1, "check": 2}
    assert batch["plans"][1]["input"] == {"refdes": "L1, L2"}
    page = lp.batch_markdown(batch)
    assert "| exists | 0603XX-12NXGRW |" in page and "use CMP-00000001-1" in page
    assert "SYM-000115 (reuse)" in page


def test_parts_file_from_a_bom_csv_or_json(tmp_path):
    bom = tmp_path / "bom.csv"
    bom.write_text("Designator;Manufacturer Part Number;Manufacturer;Value\n"
                   "R1;RC0402;Yageo;10k\nU1;STM32H7S3L8H6;ST;\n;;;\n", "utf-8")
    assert lp.read_parts_file(bom) == [
        {"mpn": "RC0402", "manufacturer": "Yageo", "value": "10k", "refdes": "R1"},
        {"mpn": "STM32H7S3L8H6", "manufacturer": "ST", "refdes": "U1"}]
    js = tmp_path / "q.json"
    js.write_text(json.dumps({"parts": [{"mpn": "A"}, "junk"]}), "utf-8")
    assert lp.read_parts_file(js) == [{"mpn": "A"}]
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n", "utf-8")
    with pytest.raises(ValueError):
        lp.read_parts_file(bad)


def test_batch_tool_writes_the_review_page(tmp_path):
    from eda_agent.tools import library_patterns as tools
    found = {}

    class Mcp:
        def tool(self):
            def keep(fn):
                found[fn.__name__] = fn
                return fn
            return keep

    tools.register_library_pattern_tools(Mcp())
    db = _library_dir(tmp_path)
    out = tmp_path / "out"
    r = asyncio.run(found["lib_plan_batch"](parts=[{"mpn": "0603XX-33NXGRW"}],
                                            database_dir=str(db), out_dir=str(out)))
    assert r["ok"] and r["counts"] == {"component only": 1}
    assert (out / "plan.md").is_file() and (out / "plan.json").is_file()
    assert asyncio.run(found["lib_plan_batch"](database_dir=str(db)))["ok"] is False
