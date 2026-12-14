# SPDX-License-Identifier: Apache-2.0
"""Pinouts from machine-readable sources: CubeMX XML, Xilinx package
files, BSDL and CSV, and the STM32 file lookup with ranged names."""
from __future__ import annotations

import asyncio
import json

import pytest

from eda_agent.partdocs import pinouts as P

CUBEMX = """<?xml version="1.0" encoding="UTF-8"?>
<Mcu Package="TFBGA9" RefName="STM32TEST8Hx" xmlns="http://dummy.com">
  <Pin Name="VSS" Position="A1" Type="Power"/>
  <Pin Name="PA0" Position="A2" Type="I/O"><Signal Name="ADC1_INP0"/><Signal Name="GPIO"/></Pin>
  <Pin Name="NRST" Position="B1" Type="Reset"/>
  <Pin Name="BOOT0" Position="B2" Type="Boot"/>
  <Pin Name="VSS" Position="C1" Type="Power"/>
</Mcu>"""

XILINX = """Device/Package xc7z010clg225 10/24/2013 09:56:13

Pin  Pin Name                Memory Byte Group  Bank  VCCAUX Group  Super Logic Region  I/O Type  No-Connect
A1   GND                     NA                 NA    NA            NA                  NA        NA
B2   IO_L1P_T0_AD0P_35       0                  35    NA            NA                  HR        NA
C3   VCCO_35                 NA                 35    NA            NA                  NA        NA

Total Number of Pins, 3
"""

BSDL = '''entity TESTCHIP is
  generic (PHYSICAL_PIN_MAP : string := "QFN8");
  constant QFN8 : PIN_MAP_STRING :=
    "TDI : 1, TDO : 2," &  -- jtag
    "D : (3, 4, 5)," &
    "VDD : 6";
end TESTCHIP;'''


def test_cubemx_xml():
    r = P.parse_cubemx_xml(CUBEMX)
    assert r["package"] == "TFBGA9" and r["part"] == "STM32TEST8Hx"
    assert [p["number"] for p in r["pins"]] == ["A1", "A2", "B1", "B2", "C1"]
    assert r["pins"][1]["functions"] == ["ADC1_INP0"]
    assert [p["type"] for p in r["pins"]] == ["power", "io", "input", "input", "power"]
    s = P.summary(r)
    assert s["repeated_names"] == {"VSS": 2} and s["pins"] == 5
    assert P.pin_table(r)[0] == {"number": "A1", "name": "VSS"}


def test_xilinx_package_file():
    r = P.parse_xilinx_pinout(XILINX)
    assert r["package"] == "xc7z010clg225"
    assert [(p["number"], p["name"], p["type"], p["bank"]) for p in r["pins"]] == [
        ("A1", "GND", "power", ""), ("B2", "IO_L1P_T0_AD0P_35", "io", "35"),
        ("C3", "VCCO_35", "power", "35")]


def test_bsdl():
    r = P.parse_bsdl(BSDL)
    assert r["part"] == "TESTCHIP" and r["package"] == "QFN8"
    assert [(p["number"], p["name"]) for p in r["pins"]] == [
        ("1", "TDI"), ("2", "TDO"), ("3", "D(0)"), ("4", "D(1)"), ("5", "D(2)"), ("6", "VDD")]
    with pytest.raises(ValueError):
        P.parse_bsdl("entity X is end X;")


def test_csv_and_file_detection(tmp_path):
    (tmp_path / "pins.csv").write_text("Pin No.;Pin Name;Type\n1;VDD;P\n2;GND;P\n", "utf-8")
    r = P.parse_file(tmp_path / "pins.csv")
    assert r["source"] == "csv" and [p["name"] for p in r["pins"]] == ["VDD", "GND"]
    for name, text, source in (("a.xml", CUBEMX, "stm32cubemx"), ("b.txt", XILINX,
                               "xilinx-package-file"), ("c.bsd", BSDL, "bsdl")):
        (tmp_path / name).write_text(text, "utf-8")
        assert P.parse_file(tmp_path / name)["source"] == source
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n", "utf-8")
    with pytest.raises(ValueError):
        P.parse_file(tmp_path / "bad.csv")


def test_stm32_names_with_ranges():
    names = ["STM32F407V(E-G)Tx", "STM32H7S3Z8Tx", "STM32C071C8TxN", "STM32C011F(4-6)Px"]
    assert P.match_stm32("STM32F407VGT6TR", names) == "STM32F407V(E-G)Tx"
    assert P.match_stm32("STM32H7S3Z8T6", names) == "STM32H7S3Z8Tx"
    assert P.match_stm32("STM32C071C8T6N", names) == "STM32C071C8TxN"
    assert P.match_stm32("STM32C011F5P6", names) is None
    assert P.stm32_candidates("STM32H7S3Z8T6")[0] == "STM32H7S3Z8Tx"


def test_stm32_lookup_fetches_once_and_caches(tmp_path):
    calls = []

    def fetch(url):
        calls.append(url)
        if url == P.ST_TREE:
            return json.dumps({"tree": [{"path": "mcu/STM32TEST8Hx.xml"},
                                        {"path": "mcu/IP/x.xml"}]}).encode()
        if url.endswith("/STM32TEST8Hx.xml"):
            return CUBEMX.encode()
        return None

    r = P.stm32_pinout("STM32TEST8H6", cache=tmp_path, fetch=fetch)
    assert r["reference"] == "STM32TEST8Hx" and len(r["pins"]) == 5
    P.stm32_pinout("STM32TEST8H6", cache=tmp_path, fetch=fetch)
    assert len(calls) == 2  # index and file once, then the cache
    with pytest.raises(LookupError):
        P.stm32_pinout("STM32NOPE1T6", cache=tmp_path, fetch=fetch)


def test_stm32_lookup_without_an_index_tries_plain_names(tmp_path):
    def fetch(url):
        return CUBEMX.encode() if url.endswith("/STM32TEST8Hx.xml") else None
    assert P.stm32_pinout("STM32TEST8H6", cache=tmp_path, fetch=fetch)["reference"] \
        == "STM32TEST8Hx"


def test_tool(tmp_path):
    from eda_agent.tools import pinouts as tool
    found = {}

    class Mcp:
        def tool(self):
            def keep(fn):
                found[fn.__name__] = fn
                return fn
            return keep

    tool.register_pinout_tools(Mcp())
    (tmp_path / "p.txt").write_text(XILINX, "utf-8")
    r = asyncio.run(found["part_get_pinout"](file=str(tmp_path / "p.txt"), functions=False))
    assert r["ok"] and r["summary"]["pins"] == 3 and "functions" not in r["pins"][0]
    assert r["pin_table"][1] == {"number": "B2", "name": "IO_L1P_T0_AD0P_35"}
    assert asyncio.run(found["part_get_pinout"](mpn="LM358"))["ok"] is False
