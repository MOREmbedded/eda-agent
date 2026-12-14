# SPDX-License-Identifier: Apache-2.0
"""Pinouts from machine-readable sources, so a symbol's pin table does not
have to be read off a datasheet PDF (rotated tables and BGA ball maps are
where that goes wrong).

Sources, best first:

- **STM32**: ST's open pin data (the STM32CubeMX MCU database, published
  on GitHub under BSD-3-Clause), one XML per MCU and package with every
  pin's position, name, type and alternate functions. Fetched on demand
  and cached; nothing from it ships with eda-agent.
- **AMD/Xilinx** package pinout files (``xc7z020clg400pkg.txt`` style):
  Pin, Pin Name, Memory Byte Group, Bank, VCCAUX Group, Super Logic
  Region, I/O Type, No-Connect.
- **BSDL** files: the ``PIN_MAP_STRING`` maps port names to pins.
- **CSV** with a pin number column and a name column, for anything else
  (a maker's pin list exported from a spreadsheet).

Every parser returns the same shape: ``{source, package, pins: [{number,
name, type, functions, bank}]}``, ``pins`` in the order of the source.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Optional

ST_RAW = "https://raw.githubusercontent.com/STMicroelectronics/STM32_open_pin_data/master/mcu/"
ST_TREE = ("https://api.github.com/repos/STMicroelectronics/STM32_open_pin_data/"
           "git/trees/master?recursive=1")
INDEX_MAX_AGE_S = 30 * 24 * 3600

#: CubeMX pin types to symbol electrical types.
_ST_TYPES = {"i/o": "io", "monoio": "io", "power": "power", "reset": "input",
             "boot": "input", "nc": "passive"}

_PACKAGING = re.compile(r"(?:[-/#](?:TR|T&R|REEL|R7|R13|CT|CUT))+$", re.I)


def _text(data: bytes | str) -> str:
    return data.decode("utf-8-sig", "replace") if isinstance(data, bytes) else data


# --- parsers -----------------------------------------------------------------------

def parse_cubemx_xml(data: bytes | str) -> dict:
    """An STM32CubeMX MCU XML: every <Pin Name Position Type> with its
    <Signal Name> children as functions."""
    root = ET.fromstring(_text(data))
    ns = re.match(r"\{.*\}", root.tag)
    prefix = ns.group(0) if ns else ""
    pins = []
    for pin in root.iter(prefix + "Pin"):
        name = pin.get("Name") or ""
        functions = [s.get("Name") for s in pin.iter(prefix + "Signal")
                     if s.get("Name") and s.get("Name") != "GPIO"]
        kind = (pin.get("Type") or "").strip()
        pins.append({"number": pin.get("Position") or "", "name": name,
                     "type": _ST_TYPES.get(kind.lower(), kind.lower() or "passive"),
                     "functions": functions, "bank": ""})
    return {"source": "stm32cubemx", "package": root.get("Package") or "",
            "part": root.get("RefName") or "", "pins": pins}


def parse_xilinx_pinout(data: bytes | str) -> dict:
    """An AMD/Xilinx package pinout text file. Rows start with a pin such
    as ``A1`` or ``AA12``; I/O names carry the bank in their suffix."""
    text = _text(data)
    device = re.search(r"Device/Package\s+(\S+)", text)
    pins = []
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 2 or not re.fullmatch(r"[A-Z]{1,2}\d{1,2}", cols[0]):
            continue
        bank = cols[3] if len(cols) >= 4 and cols[3] != "NA" else ""
        io_type = cols[6] if len(cols) >= 7 and cols[6] != "NA" else ""
        name = cols[1]
        upper = name.upper()
        if upper.startswith(("GND", "VCC", "VCCO", "VCCINT", "VCCAUX", "VCCBRAM", "VCCPINT",
                             "VCCPAUX", "VCCPLL", "VCCO_", "VCCADC", "GNDADC", "VCCBATT")):
            kind = "power"
        elif upper in ("NC",) or upper.startswith("NC_"):
            kind = "passive"
        else:
            kind = "io"
        pins.append({"number": cols[0], "name": name, "type": kind, "functions": [],
                     "bank": bank, "io_type": io_type})
    return {"source": "xilinx-package-file", "package": device.group(1) if device else "",
            "part": device.group(1) if device else "", "pins": pins}


def parse_bsdl(data: bytes | str) -> dict:
    """A BSDL file's PIN_MAP_STRING: ``"NAME : P1, BUS : (P2, P3), ..."``;
    a bus gets one pin per member as ``BUS(i)``."""
    text = _text(data)
    text = re.sub(r"--[^\n]*", "", text)
    match = re.search(r"PIN_MAP_STRING\s*:=\s*(.*?);", text, re.S | re.I)
    if not match:
        raise ValueError("no PIN_MAP_STRING in the BSDL file")
    body = "".join(re.findall(r'"([^"]*)"', match.group(1)))
    package = re.search(r'constant\s+(\w+)\s*:\s*PIN_MAP_STRING', text, re.I)
    entity = re.search(r"entity\s+(\w+)\s+is", text, re.I)
    pins = []
    for name, pads in re.findall(r"(\w+)\s*:\s*(\([^)]*\)|[^,]+)", body):
        pads = pads.strip()
        if pads.startswith("("):
            for i, pad in enumerate(p.strip() for p in pads[1:-1].split(",")):
                pins.append({"number": pad, "name": f"{name}({i})", "type": "", "functions": [],
                             "bank": ""})
        else:
            pins.append({"number": pads, "name": name, "type": "", "functions": [], "bank": ""})
    return {"source": "bsdl", "package": package.group(1) if package else "",
            "part": entity.group(1) if entity else "", "pins": pins}


_NUMBER_COLS = ("pin", "pin number", "pin no", "pin no.", "number", "ball", "ball number",
                "position", "pad", "pin #")
_NAME_COLS = ("name", "pin name", "signal", "signal name", "function", "ball name")


def parse_pin_csv(data: bytes | str) -> dict:
    """A CSV (comma, semicolon or tab) with a pin number column and a name
    column, found by their headers."""
    text = _text(data)
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    rows = list(csv.reader(io.StringIO(text), dialect))
    for i, row in enumerate(rows[:10]):
        heads = [c.strip().lower() for c in row]
        num = next((heads.index(c) for c in _NUMBER_COLS if c in heads), None)
        nam = next((heads.index(c) for c in _NAME_COLS if c in heads), None)
        if num is not None and nam is not None and num != nam:
            pins = [{"number": r[num].strip(), "name": r[nam].strip(), "type": "",
                     "functions": [], "bank": ""}
                    for r in rows[i + 1:] if len(r) > max(num, nam) and r[num].strip()]
            return {"source": "csv", "package": "", "part": "", "pins": pins}
    raise ValueError("no pin number and name columns found in the first 10 rows")


def parse_file(path: str | Path) -> dict:
    """Pick the parser by content: CubeMX XML, BSDL, Xilinx text or CSV."""
    data = Path(path).read_bytes()
    text = _text(data)
    head = text[:4000]
    if "<Mcu" in head:
        result = parse_cubemx_xml(text)
    elif re.search(r"PIN_MAP_STRING", text, re.I):
        result = parse_bsdl(text)
    elif "Device/Package" in head or re.search(r"^\s*Pin\s+Pin Name", head, re.M):
        result = parse_xilinx_pinout(text)
    else:
        result = parse_pin_csv(text)
    result["file"] = str(path)
    return result


# --- STM32 lookup -----------------------------------------------------------------------

def _range_regex(ref: str) -> re.Pattern:
    """A CubeMX file name as a pattern: ``STM32F407V(E-G)Tx`` matches
    STM32F407VETx and STM32F407VGTx."""
    out, i = [], 0
    for m in re.finditer(r"\(([^)]*)\)", ref):
        out.append(re.escape(ref[i:m.start()]))
        out.append("(?:" + "|".join(re.escape(a) for a in m.group(1).split("-")) + ")")
        i = m.end()
    out.append(re.escape(ref[i:]))
    return re.compile("".join(out), re.I)


def stm32_candidates(mpn: str) -> list[str]:
    """CubeMX reference names an STM32 MPN can have: the temperature digit
    (and anything after it) replaced by ``x``, with an optional option
    letter kept: STM32H7S3Z8T6 -> STM32H7S3Z8Tx, STM32C071C8T6N ->
    STM32C071C8TxN."""
    m = _PACKAGING.sub("", (mpn or "").strip().upper())
    out = []
    for i in range(len(m) - 1, 8, -1):
        if m[i].isdigit():
            out.append(m[:i] + "x" + m[i + 1:])
            out.append(m[:i] + "x")
    return list(dict.fromkeys(out))


def match_stm32(mpn: str, names: list[str]) -> Optional[str]:
    """The CubeMX file name (without .xml) for an MPN, from the list of
    file names; None when no file fits."""
    patterns = [(n, _range_regex(n)) for n in names]
    for cand in stm32_candidates(mpn):
        for name, pat in patterns:
            if pat.fullmatch(cand):
                return name
    return None


Fetch = Callable[[str], Optional[bytes]]


def _http_fetch(url: str) -> Optional[bytes]:
    from .http import HttpClient
    result = HttpClient(timeout=30).get(url)
    return result.body if result.ok else None


def _st_index(cache: Path, fetch: Fetch) -> list[str]:
    """The CubeMX file names, from the cache when fresh, else from GitHub."""
    path = cache / "stm32-index.json"
    if path.is_file() and time.time() - path.stat().st_mtime < INDEX_MAX_AGE_S:
        try:
            return json.loads(path.read_text("utf-8"))
        except ValueError:
            pass
    body = fetch(ST_TREE)
    if not body:
        return []
    tree = json.loads(body).get("tree") or []
    names = [t["path"][4:-4] for t in tree
             if t.get("path", "").startswith("mcu/") and t["path"].endswith(".xml")
             and "/" not in t["path"][4:]]
    cache.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(names), "utf-8")
    return names


def stm32_pinout(mpn: str, cache: Optional[Path] = None,
                 fetch: Optional[Fetch] = None) -> dict:
    """Pinout of an STM32 MPN from ST's open pin data (cached)."""
    fetch = fetch or _http_fetch
    if cache is None:
        from ..libimport.providers._http import cache_dir
        cache = cache_dir() / "pinouts"
    names = _st_index(cache, fetch)
    ref = match_stm32(mpn, names) if names else None
    tried = stm32_candidates(mpn)[:4]
    if ref is None and not names:
        # no index: try the plain names straight away
        for cand in tried:
            body = fetch(ST_RAW + cand + ".xml")
            if body:
                ref, data = cand, body
                break
        else:
            raise LookupError(f"no ST pin data for {mpn} (tried {', '.join(tried)}; "
                              "the file index could not be read)")
    elif ref is None:
        raise LookupError(f"no ST pin data file fits {mpn} (as {', '.join(tried)})")
    else:
        local = cache / (re.sub(r"[^\w().-]", "_", ref) + ".xml")
        if local.is_file():
            data = local.read_bytes()
        else:
            data = fetch(ST_RAW + ref + ".xml")
            if not data:
                raise LookupError(f"ST pin data file {ref}.xml could not be fetched")
            cache.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)
    result = parse_cubemx_xml(data)
    result.update(mpn=mpn, reference=ref, url=ST_RAW + ref + ".xml")
    return result


def pin_table(pinout: dict) -> list[dict[str, Any]]:
    """The pins as lib_verify_item's ``pin_table``: number and name."""
    return [{"number": p["number"], "name": p["name"]} for p in pinout.get("pins") or []]


def summary(pinout: dict) -> dict:
    pins = pinout.get("pins") or []
    kinds: dict[str, int] = {}
    for p in pins:
        kinds[p.get("type") or "?"] = kinds.get(p.get("type") or "?", 0) + 1
    names: dict[str, int] = {}
    for p in pins:
        names[p["name"]] = names.get(p["name"], 0) + 1
    numbers: dict[str, int] = {}
    for p in pins:
        numbers[p["number"]] = numbers.get(p["number"], 0) + 1
    return {"pins": len(pins), "types": kinds,
            "repeated_names": {n: c for n, c in names.items() if c > 1},
            "shared_numbers": {n: c for n, c in numbers.items() if c > 1}}
