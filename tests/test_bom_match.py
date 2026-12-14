# SPDX-License-Identifier: Apache-2.0
"""Reference BOM against the managed library: tiers, evidence, readers."""

from __future__ import annotations

import csv
import zipfile
from pathlib import Path

import pytest

from eda_agent.design import bom_match as bm

COMPONENT_HEADER = ["Name", "Comment", "Description", "Folder", "Lifecycle",
                    "Symbols", "Footprints", "Manufacturer / MPN", "Placements",
                    "Package / Case", "Power", "Temperature Coefficient",
                    "Tolerance", "Value", "Voltage Rating"]

COMPONENTS = [
    ["CMP-00000001-2", "STM32G071KBU6", "IC, MCU", "Components/IC/MCU", "Released",
     "SYM-000010-1", "PCC-000100-1", "STMicroelectronics STM32G071KBU6", "3",
     "", "", "", "", "", ""],
    ["CMP-00000002-1", "TPS62130", "IC, buck", "Components/IC/Power", "Draft",
     "SYM-000011-1", "PCC-000101-1", "Texas Instruments TPS62130RGTR", "0",
     "", "", "", "", "", ""],
    ["CMP-02-000001-2", "CAP-0402-50V-10%-X7R-100nF", "CAP, CER, 100nF, 50V, 10%, X7R, 0402",
     "Components (Generics-RLC)/Generic Capacitor/Generic Ceramic Chip/0402", "Draft",
     "SYM-000004-2", "PCC-000015-2", "Yageo Group CC0402KRX7R9BB104", "0",
     "0402 (1005 Metric)", "", "X7R", "±10%", "100nF", "50V"],
    ["CMP-02-000002-2", "CAP-0402-10V-10%-X7S-1uF", "CAP, CER, 1µF, 10V, 10%, X7S, 0402",
     "Components (Generics-RLC)/Generic Capacitor/Generic Ceramic Chip/0402", "Draft",
     "SYM-000004-2", "PCC-000015-2", "Murata GRM155C71A105KE11D", "0",
     "0402 (1005 Metric)", "", "X7S", "±10%", "1µF", "10V"],
    ["CMP-01-000001-2", "RES-0402-1%-0.1W-10kR", "RES, 10k Ohm, ±1%, 0.1W, 0402",
     "Components (Generics-RLC)/Generic Resistor/Generic Chip/Generic 0402", "Draft",
     "SYM-000002-1", "PCC-000001-3", "Panasonic ERJ-2RKF1002X", "5",
     "0402 (1005 Metric)", "100mW", "", "±1%", "10k", ""],
    ["CMP-01-000002-2", "RES-0402-5%-0.063W-10kR", "RES, 10k Ohm, ±5%, 0.063W, 0402",
     "Components (Generics-RLC)/Generic Resistor/Generic Chip/Generic 0402", "Draft",
     "SYM-000002-1", "PCC-000001-3", "Panasonic ERJ-2GEJ103X", "0",
     "0402 (1005 Metric)", "63mW", "", "±5%", "10k", ""],
    ["CMP-01-000003-2", "RES-0402-Jumper-0.063W-0R", "RES, 0 Ohm, Jumper, 0.063W, 0402",
     "Components (Generics-RLC)/Generic Resistor/Generic Chip/Generic 0402 Jumper", "Draft",
     "SYM-000002-1", "PCC-000001-3", "Panasonic ERJ-2GE0R00X", "0",
     "0402 (1005 Metric)", "63mW", "", "", "", ""],
]

FOOTPRINTS = [
    ["PCC-000157-1", "QFN50P400X400X80_HS-25N", "QFN, 24-Leads, Body 4.00x4.00mm, Pitch 0.50mm",
     "Models/Footprints/QFN", "Draft", "1", "", ""],
    ["PCC-000210-2", "TI_RMQ0024A", "WQFN, 24-Leads, Body 3.00x3.00mm, Pitch 0.4mm",
     "Models/Footprints/QFN", "Draft", "1", "", ""],
    ["PCC-000129-2", "SOT95P280X145-5N", "SOT23, 5-Leads, Body 2.90x2.80mm, Pitch 0.95mm",
     "Models/Footprints/SOT", "Draft", "1", "", ""],
    ["PCC-000241-1", "SOT65P210X110-5L", "SOT23, 5-Leads, Body 2.00x2.10mm, Pitch 0.65mm",
     "Models/Footprints/SOT", "Draft", "1", "", ""],
    ["PCC-000165-1", "ST_SOT23-6L_SOT95P280X145-6N", "SOT23, 6-Leads, Body 2.93x2.80mm",
     "Models/Footprints/SOT", "Draft", "1", "", ""],
]
ITEM_HEADER = ["Name", "Comment", "Description", "Folder", "Lifecycle",
               "Used by components", "Created", "Released"]


def _write(path: Path, header: list[str], rows: list[list[str]]) -> Path:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


@pytest.fixture()
def library(tmp_path: Path) -> bm.Library:
    _write(tmp_path / "components_all.csv", COMPONENT_HEADER, COMPONENTS)
    _write(tmp_path / "footprints.csv", ITEM_HEADER, FOOTPRINTS)
    _write(tmp_path / "symbols.csv", ITEM_HEADER,
           [["SYM-000002-1", "RES", "Resistor", "Models/Symbols", "Draft", "1", "", ""]])
    return bm.load_library([tmp_path])


BOM_HEADER = ["Designator", "Quantity", "Manufacturer", "Manufacturer Part Number",
              "Value", "Description", "Package"]


def _bom(tmp_path: Path, rows: list[list[str]], name: str = "bom.csv") -> Path:
    return _write(tmp_path / name, BOM_HEADER, rows)


def _tiers(result: dict) -> dict[str, str]:
    return {" ".join(l["designators"]): l["tier"] for l in result["lines"]}


def test_library_loads_every_kind(library):
    assert len(library.parts) == 7
    assert len(library.footprints) == 5
    assert len(library.symbols) == 1
    assert ("capacitor", "0402") in library.generics


def test_exact_mpn_ignores_case_and_punctuation(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["U1", "1", "ST", "stm32g071kbu6", "", "MCU", "UFQFPN32"]]),
                     library)
    line = r["lines"][0]
    assert line["tier"] == "exact"
    assert line["match"]["name"] == "CMP-00000001-2"


def test_packaging_suffix_is_its_own_tier_and_names_the_suffix(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["U2", "1", "TI", "TPS62130RGT", "", "Buck", "VQFN-16"]]),
                     library)
    line = r["lines"][0]
    assert line["tier"] == "packaging"
    assert "'r'" in line["evidence"]


def test_packaging_never_folds_a_different_part():
    assert bm.packaging_suffix("tps62130rgt", "tps62130rgtr") == "r"
    assert bm.packaging_suffix("tps62130", "tps62133") is None      # other part
    assert bm.packaging_suffix("stm32f103c8", "stm32f103c8t6") is None  # grade, not reel
    assert bm.packaging_suffix("lm358", "lm358dr") is None           # package letter


def test_generic_capacitor_checks_ratings_in_the_safe_direction(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [
        ["C1 C2", "2", "Murata", "GRM155R71C104KA88D", "100nF", "CAP 100nF 16V X7R", "0402"],
        ["C3", "1", "Samsung", "CL05A105KA5NQNC", "1uF", "1uF 25V X5R MLCC", "0402"],
    ]), library)
    by = {l["designators"][0]: l for l in r["lines"]}
    assert by["C1"]["tier"] == "generic"
    assert by["C1"]["match"]["comment"] == "CAP-0402-50V-10%-X7R-100nF"
    assert "voltage" in by["C1"]["checked"] and "dielectric" in by["C1"]["checked"]
    assert by["C1"]["needs_approval"] is True
    # 1uF exists but only at 10V: create, with the near miss and its reason.
    assert by["C3"]["tier"] == "create"
    assert by["C3"]["near_misses"][0]["comment"] == "CAP-0402-10V-10%-X7S-1uF"
    assert "voltage 10V" in by["C3"]["near_misses"][0]["reason"]
    assert r["approvals"][0]["substitute"] == "CMP-02-000001-2"


def test_generic_resistor_prefers_used_and_default_tolerance(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["R1", "1", "", "", "10k", "", "0402"]]), library)
    line = r["lines"][0]
    assert line["tier"] == "generic"
    assert line["match"]["comment"] == "RES-0402-1%-0.1W-10kR"
    assert "tolerance" in line["unchecked"]


def test_generic_resistor_rejects_lower_power_and_looser_tolerance(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["R2", "1", "", "", "10k", "10k 0.1% 0.2W", "0402"]]),
                     library)
    assert r["lines"][0]["tier"] == "create"


def test_zero_ohm_jumper_is_not_read_from_the_chip_size(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["R3", "1", "", "RC0402JR-070RL", "0R", "", "0402"]]),
                     library)
    line = r["lines"][0]
    assert line["tier"] == "generic"
    assert line["match"]["comment"] == "RES-0402-Jumper-0.063W-0R"


def test_reuse_models_checks_family_pins_and_body(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [
        ["U3", "1", "TI", "TLV320ADC6140IRTWR", "", "Audio ADC", "WQFN-24 4x4mm"],
        ["U4", "1", "TI", "TPS7A2033PDBVR", "", "LDO", "SOT-23-5"],
    ]), library)
    by = {l["designators"][0]: l for l in r["lines"]}
    assert by["U3"]["tier"] == "reuse_models"
    assert [f["item"] for f in by["U3"]["footprints"]] == ["PCC-000157"]   # not the 3x3
    fps = [f["item"] for f in by["U4"]["footprints"]]
    assert fps == ["PCC-000129"]          # not the 0.65 mm SC70 nor the 6-lead
    queue = {q["mpn"]: q for q in r["creation_queue"]}
    assert queue["TPS7A2033PDBVR"]["hint_footprints"] == ["PCC-000129"]
    assert queue["TPS7A2033PDBVR"]["package"] == "SOT23-5"


def test_create_queue_carries_the_planner_fields(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["Y1", "1", "Abracon", "ABM8-24.000MHZ-B2-T", "24MHz",
                                      "Crystal 24MHz", "3.2x2.5mm"]]), library)
    q = r["creation_queue"][0]
    for key in ("mpn", "manufacturer", "description", "package", "component_type",
                "parameters"):
        assert key in q
    assert q["component_type"] == "Crystal"
    assert r["summary"]["create"] == {"lines": 1, "parts": 1}


def test_family_word_in_prose_is_not_a_package():
    assert bm.parse_package("Zynq-7000 SoC FPGA") is None
    assert bm.parse_package("SO-8").family == "SOIC"
    assert bm.parse_package("CLG225").family == "BGA"
    pkg = bm.parse_package("SOIC127P600X175-8N")
    assert (pkg.family, pkg.pins) == ("SOIC", 8)
    pkg = bm.parse_package("HUQFN50P300X300X65_HS-17N")
    assert (pkg.family, pkg.pins, pkg.body) == ("QFN", 17, (3.0, 3.0))


def test_read_bom_finds_header_below_title_rows_and_expands_ranges(tmp_path):
    path = tmp_path / "bom.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Vendor EVK bill of materials"])
        w.writerow([])
        w.writerow(["Item", "Qty", "Reference", "Value", "Mfr", "Mfr Part Number", "DNP"])
        w.writerow(["1", "3", "C1-C3", "100nF", "Murata", "GRM155R71C104KA88D", ""])
        w.writerow(["2", "1", "R9", "10k", "Yageo", "RC0402FR-0710KL", "DNP"])
    lines = bm.read_bom(path)
    assert lines[0].designators == ["C1", "C2", "C3"]
    assert lines[0].manufacturer == "Murata"
    assert lines[1].dnp is True


def test_read_bom_xlsx_with_the_standard_library(tmp_path):
    path = tmp_path / "bom.xlsx"
    shared = ["Designator", "Manufacturer Part Number", "Description", "U1",
              "STM32G071KBU6", "MCU"]
    sst = "".join(f"<si><t>{s}</t></si>" for s in shared)
    sheet = ('<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
             '<c r="C1" t="s"><v>2</v></c></row>'
             '<row r="2"><c r="A2" t="s"><v>3</v></c><c r="B2" t="s"><v>4</v></c>'
             '<c r="C2" t="s"><v>5</v></c></row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{sst}</sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   f"<worksheet {ns}><sheetData>{sheet}</sheetData></worksheet>")
    lines = bm.read_bom(path)
    assert [(l.designators, l.mpn) for l in lines] == [(["U1"], "STM32G071KBU6")]


def test_bom_without_a_header_is_refused(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2\n", "utf-8")
    with pytest.raises(ValueError, match="no header row"):
        bm.read_bom(path)


def test_report_csv(library, tmp_path):
    r = bm.match_bom(_bom(tmp_path, [["U1", "1", "ST", "STM32G071KBU6", "", "", ""]]), library)
    out = bm.write_report_csv(r, tmp_path / "report.csv")
    rows = list(csv.reader(open(out, encoding="utf-8-sig")))
    assert rows[1][8] == "exact" and rows[1][9] == "CMP-00000001-2"


def test_scanned_database_json_is_read(tmp_path):
    import json
    db = tmp_path / "db"
    db.mkdir()
    (db / "components.json").write_text(json.dumps([{
        "name": "CMP-00000009-1", "comment": "LM358", "description": "Op-amp",
        "folder": "Components/IC", "lifecycle": "Released", "symbols": ["SYM-1"],
        "footprints": ["PCC-1"], "manufacturer_parts": [
            {"manufacturer": "TI", "mpn": "LM358DR"}], "parameters": {}}]), "utf-8")
    lib = bm.load_library([db])
    line = bm.match_line(bm.BomLine(["U1"], 1, mpn="LM358DR"), lib)
    assert line["tier"] == "exact"
