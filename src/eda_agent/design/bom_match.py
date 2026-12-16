# SPDX-License-Identifier: Apache-2.0
"""Match a reference design's BOM against your managed library, offline.

Porting a vendor dev kit or reference design starts with one question per
BOM line: do we already have this part? This module answers it for every
line at once, against an offline copy of the Altium 365 library (the
profile's scanned database, or the CSV export of it), and sorts the lines
into tiers:

``exact``
    The reference MPN is listed on a library component (case, spaces and
    punctuation ignored). Same part, nothing to approve.
``packaging``
    The MPNs differ only by a known packaging or reel suffix
    (``-TR``, ``/R7``, ``T&R``, ``,115``...). Same die and package as far
    as the name says; the evidence names the suffix so a person can see it.
``generic``
    A resistor or capacitor with no MPN match, matched to a generic
    component by kind, value and package, with the ratings that the BOM
    states checked in the safe direction (voltage and power equal or
    higher, tolerance equal or tighter, dielectric equal or better). This
    is a substitution: it is listed for approval, never applied silently.
``reuse_models``
    No component, but footprints (or, for simple kinds, symbols) for the
    same package already exist. Only the component item is new; the
    footprint candidates still have to be checked against the datasheet.
``create``
    Nothing fits. The line goes to the creation queue.

What it refuses to do mirrors ``libimport.providers.normalise_mpn``: no
wildcard folding (``STM32F103C8Tx`` is a family, not a part), and no
parametric match for anything but simple passives, because a datasheet
parameter that kills a substitution is routinely absent from a catalogue.

Everything here is pure Python and reads files only; it never talks to
Altium or the network.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional
from xml.etree import ElementTree

from .value_parser import try_parse_value

#: Suffixes that only say how the part is packed for assembly (reel, tape,
#: cut tape, tray) or its lead-free marking. Compared after normalisation
#: (lower case, alphanumerics only), longest first.
PACKAGING_SUFFIXES = (
    "reel7", "reel13", "reel", "tape", "trpbf", "pbf", "tr13", "tr7", "tr",
    "r7", "r13", "rl7", "rl", "ct", "t&r", "tnr", "115", "215", "235", "315",
)
#: How far a packaging suffix may run past the shorter MPN: one suffix,
#: never a second family letter plus a suffix.
_MAX_SUFFIX_LEN = 6

#: Imperial chip sizes and their metric names.
CHIP_SIZES = {
    "01005": "0402M", "0201": "0603M", "0402": "1005M", "0603": "1608M",
    "0805": "2012M", "1206": "3216M", "1210": "3225M", "1812": "4532M",
    "2010": "5025M", "2220": "5750M", "2512": "6432M",
}
_METRIC_TO_IMPERIAL = {v[:-1]: k for k, v in CHIP_SIZES.items()}

#: Dielectrics from best to worst for stability. A candidate may be the
#: same or better than the BOM's; a class-1 part never stands in for
#: nothing better than class 2 being asked, it is simply better.
DIELECTRIC_RANK = {
    "c0g": 0, "np0": 0, "u2j": 1, "x8g": 1, "x8r": 2, "x8l": 2, "x8m": 2,
    "x7r": 3, "x7s": 4, "x7t": 4, "x6s": 5, "x5r": 6, "y5v": 9, "z5u": 9,
}

_KIND_BY_PREFIX = {"R": "resistor", "C": "capacitor", "L": "inductor",
                   "FB": "ferrite", "D": "diode", "LED": "led", "Y": "crystal",
                   "X": "crystal", "U": "ic", "Q": "transistor", "J": "connector",
                   "P": "connector", "SW": "switch", "TP": "testpoint"}


# --- small parsers -------------------------------------------------------------

def norm_mpn(mpn: str) -> str:
    """The same folding as ``providers.normalise_mpn``, kept local so this
    module imports nothing heavy. ``&`` survives because ``T&R`` is a suffix."""
    return "".join(c for c in str(mpn or "").lower() if c.isalnum() or c == "&")


def packaging_suffix(a: str, b: str) -> Optional[str]:
    """The packaging suffix that turns one normalised MPN into the other, or
    None when they differ by anything else.

    Besides the listed suffixes, a single ``r`` or ``t`` counts after a
    letter (TI's ``RGT`` -> ``RGTR``, reel; ``DBVR`` vs ``DBVT``, large vs
    small reel), never after a digit, where it would be a part letter."""
    if not a or not b or a == b:
        return None
    if len(a) == len(b) and a[:-1] == b[:-1] and {a[-1], b[-1]} == {"r", "t"} \
            and len(a) >= 6 and a[-2].isalpha():
        return "r/t"
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    if not long_.startswith(short) or len(short) < 5:
        return None
    rest = long_[len(short):]
    if len(rest) > _MAX_SUFFIX_LEN:
        return None
    if rest in ("r", "t"):
        return rest if short[-1].isalpha() else None
    for suffix in PACKAGING_SUFFIXES:
        if rest == suffix:
            return suffix
    return None


def chip_size(text: str) -> Optional[str]:
    """The imperial chip size named in a package or footprint text:
    ``0402``, ``C0402``, ``0402 (1005 Metric)``, ``CAPC1005X55N`` -> ``0402``."""
    t = (text or "").upper()
    m = re.search(r"(?<!\d)(01005|0201|0402|0603|0805|1206|1210|1812|2010|2220|2512)(?!\d)", t)
    if m:
        return m.group(1)
    m = re.search(r"(?:CAPC|RESC|INDC|CAP_|RES_)(\d{4})", t)
    if m and m.group(1) in _METRIC_TO_IMPERIAL:
        return _METRIC_TO_IMPERIAL[m.group(1)]
    m = re.search(r"(?<!\d)(\d{4})\s*(?:METRIC|M\b)", t)
    if m and m.group(1) in _METRIC_TO_IMPERIAL:
        return _METRIC_TO_IMPERIAL[m.group(1)]
    return None


def _quantity(text: str, unit: str) -> Optional[float]:
    """A number with one unit letter in a free text: ``25V``, ``0.1W``,
    ``1/10W`` -> float. The unit is required, so ``16`` alone says nothing."""
    t = (text or "").replace(",", ".")
    m = re.search(rf"(\d+)\s*/\s*(\d+)\s*{unit}\b", t, re.I)
    if m:
        return int(m.group(1)) / int(m.group(2))
    m = re.search(rf"(\d+(?:\.\d+)?)\s*([kmu]?)\s*{unit}\b", t, re.I)
    if not m:
        return None
    scale = {"": 1.0, "k": 1e3, "m": 1e-3, "u": 1e-6}[m.group(2).lower()]
    return float(m.group(1)) * scale


def _tolerance_pct(text: str) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", (text or "").replace(",", "."))
    return float(m.group(1)) if m else None


def _dielectric(text: str) -> Optional[str]:
    m = re.search(r"\b(C0G|NP0|U2J|X8G|X8R|X8L|X8M|X7R|X7S|X7T|X6S|X5R|Y5V|Z5U)\b",
                  (text or "").upper())
    return m.group(1).lower() if m else None


def _value(text: str, kind: str) -> Optional[float]:
    """The R or C value in a BOM value or description cell."""
    t = (text or "").strip()
    if not t:
        return None
    unit = "F" if kind == "capacitor" else ("H" if kind == "inductor" else "")
    candidates = []
    if kind == "resistor":
        candidates += re.findall(r"(\d+(?:[.,]\d+)?\s*[kKmMR]?\d*)\s*(?:Ohm|ohm|Ω|R\b)?", t)
    else:
        candidates += re.findall(rf"(\d+(?:[.,]\d+)?\s*[pnuµmk]?\d*)\s*{unit}?", t)
    first = t.split(",")[0].split()[0] if t.split() else ""
    if kind == "resistor" and re.fullmatch(r"0+(?:[.,]0+)?\s*(?:R|Ohm|ohm|Ω)?|0R0+|jumper",
                                           first, re.I):
        return 0.0
    for cand in [first, *candidates]:
        if re.fullmatch(r"(?:01005|0201|0402|0603|0805|1206|1210|1812|2010|2220|2512)", cand):
            continue    # a chip size, not a value
        cand = cand.replace(",", ".").replace(" ", "").replace("µ", "u")
        if kind == "resistor" and cand.endswith(("ohm", "Ohm")):
            cand = cand[:-3]
        v = try_parse_value(cand)
        if v is not None and v > 0:
            if kind == "capacitor" and not re.search(r"[pnum]", cand) and v > 1:
                continue    # "16" in "16V" is no capacitance
            return v
    return None


def _close(a: float, b: float, rel: float = 0.005) -> bool:
    if a == 0 or b == 0:
        return a == b
    return abs(a - b) <= rel * max(abs(a), abs(b))


# --- the library ---------------------------------------------------------------

@dataclass
class LibPart:
    """One library component in the shape the matcher needs."""
    name: str
    comment: str = ""
    description: str = ""
    folder: str = ""
    lifecycle: str = ""
    symbols: list[str] = field(default_factory=list)
    footprints: list[str] = field(default_factory=list)
    mpns: list[tuple[str, str]] = field(default_factory=list)   # (manufacturer, mpn)
    params: dict[str, str] = field(default_factory=dict)
    placements: int = 0

    @property
    def kind(self) -> Optional[str]:
        f = self.folder.lower()
        if "resistor" in f:
            return "resistor"
        if "capacitor" in f:
            return "capacitor"
        return None

    def summary(self) -> dict[str, Any]:
        return {"name": self.name, "comment": self.comment,
                "description": self.description, "folder": self.folder,
                "lifecycle": self.lifecycle, "symbols": self.symbols,
                "footprints": self.footprints,
                "mpns": [f"{m} {p}".strip() for m, p in self.mpns]}


@dataclass
class LibItem:
    """A symbol or footprint item (no component)."""
    name: str
    comment: str = ""
    description: str = ""
    folder: str = ""


@dataclass
class Library:
    parts: list[LibPart]
    footprints: list[LibItem] = field(default_factory=list)
    symbols: list[LibItem] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.by_mpn: dict[str, list[LibPart]] = {}
        self.generics: dict[tuple[str, str], list[LibPart]] = {}
        for p in self.parts:
            for _, mpn in p.mpns:
                key = norm_mpn(mpn)
                if key:
                    self.by_mpn.setdefault(key, []).append(p)
            if p.kind:
                size = chip_size(p.params.get("Package / Case", "")) \
                    or chip_size(p.comment) or chip_size(p.description)
                if size:
                    self.generics.setdefault((p.kind, size), []).append(p)
        # Prefix index for the packaging tier: an MPN's first 5 characters.
        self._by_prefix: dict[str, list[str]] = {}
        for key in self.by_mpn:
            self._by_prefix.setdefault(key[:5], []).append(key)

    def packaging_matches(self, mpn_key: str) -> list[tuple[str, str]]:
        """(library MPN key, suffix) pairs that differ from ``mpn_key`` only
        by a packaging suffix."""
        out = []
        for key in self._by_prefix.get(mpn_key[:5], []):
            suffix = packaging_suffix(mpn_key, key)
            if suffix:
                out.append((key, suffix))
        return out


def _split_mpns(cell: str) -> list[tuple[str, str]]:
    """``"Murata GRM155R71C104KA88D; Yageo Group CC0402"`` -> pairs. The
    MPN is the last word: manufacturer names have spaces, MPNs do not."""
    out = []
    for chunk in (cell or "").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        head, _, tail = chunk.rpartition(" ")
        out.append((head.strip(), tail.strip()) if head else ("", chunk))
    return out


def _split_list(cell: str) -> list[str]:
    return [s.strip() for s in (cell or "").split(";") if s.strip()]


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _part_from_csv(row: dict[str, str]) -> LibPart:
    known = {"Name", "Comment", "Description", "Folder", "Lifecycle", "Revision",
             "Symbols", "Footprints", "Manufacturer / MPN", "Used in projects",
             "Placements", "Placed with older revision",
             "Placed with an older revision", "Created", "Modified", "Type",
             "3D model"}
    try:
        placements = int(row.get("Placements") or 0)
    except ValueError:
        placements = 0
    return LibPart(
        name=row.get("Name", ""), comment=row.get("Comment", ""),
        description=row.get("Description", ""), folder=row.get("Folder", ""),
        lifecycle=row.get("Lifecycle", ""),
        symbols=_split_list(row.get("Symbols", "")),
        footprints=_split_list(row.get("Footprints", "")),
        mpns=_split_mpns(row.get("Manufacturer / MPN", "")),
        params={k: v for k, v in row.items() if k and k not in known and v},
        placements=placements)


def _part_from_json(c: dict) -> LibPart:
    return LibPart(
        name=c.get("name", ""), comment=c.get("comment", ""),
        description=c.get("description", ""), folder=c.get("folder", ""),
        lifecycle=c.get("lifecycle", ""), symbols=list(c.get("symbols") or []),
        footprints=list(c.get("footprints") or []),
        mpns=[(m.get("manufacturer", ""), m.get("mpn", ""))
              for m in c.get("manufacturer_parts") or []],
        params={k: str(v) for k, v in (c.get("parameters") or {}).items() if v},
        placements=int(c.get("placements") or 0))


def _items_from_csv(path: Path) -> list[LibItem]:
    return [LibItem(r.get("Name", ""), r.get("Comment", ""), r.get("Description", ""),
                    r.get("Folder", "")) for r in _read_csv_rows(path)]


def _items_from_json(path: Path) -> list[LibItem]:
    data = json.loads(path.read_text("utf-8"))
    return [LibItem(d.get("name", ""), d.get("comment", ""), d.get("description", ""),
                    d.get("folder", "")) for d in data if isinstance(d, dict)]


def load_library(paths: Iterable[str | Path]) -> Library:
    """Load components, footprints and symbols from any mix of:

    * a scanned database folder (``components.json`` + ``footprints.json``
      + ``symbols.json``, written by ``altium365_scan_library``);
    * an export folder or files: ``components*.csv`` (several are merged,
      duplicates by name dropped), ``footprints.csv``, ``symbols.csv``.
    """
    parts: dict[str, LibPart] = {}
    footprints: dict[str, LibItem] = {}
    symbols: dict[str, LibItem] = {}
    sources: list[str] = []
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(p.glob("components*.json")) + sorted(p.glob("components*.csv"))
            files += [f for f in (p / "footprints.json", p / "footprints.csv",
                                  p / "symbols.json", p / "symbols.csv") if f.is_file()]
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"library path not found: {p}")
    for f in files:
        stem, suffix = f.stem.lower(), f.suffix.lower()
        if stem.startswith("components"):
            if suffix == ".json":
                rows = [_part_from_json(c) for c in json.loads(f.read_text("utf-8"))]
            else:
                rows = [_part_from_csv(r) for r in _read_csv_rows(f)]
            for r in rows:
                parts.setdefault(r.name, r)
        elif stem.startswith("footprints"):
            for i in (_items_from_json(f) if suffix == ".json" else _items_from_csv(f)):
                footprints.setdefault(i.name, i)
        elif stem.startswith("symbols"):
            for i in (_items_from_json(f) if suffix == ".json" else _items_from_csv(f)):
                symbols.setdefault(i.name, i)
        else:
            continue
        sources.append(str(f))
    return Library(list(parts.values()), list(footprints.values()),
                   list(symbols.values()), sources)


# --- the BOM ---------------------------------------------------------------------

_HEADER_ALIASES = {
    "designators": ("designator", "designators", "reference", "references", "refdes",
                    "ref des", "ref", "part reference", "reference designator",
                    "reference designators", "ref designator", "item reference"),
    "quantity": ("quantity", "qty", "qty.", "count"),
    "mpn": ("manufacturer part number", "manufacturer part", "mfr part number",
            "mfr. part number", "mfr part #", "mfr. part #", "mfg part number",
            "mfg part #", "mpn", "part number", "manufacturer_part_number",
            "manufacturer pn", "mfr pn", "mfr_pn", "part no", "part no."),
    "manufacturer": ("manufacturer", "manufacturer name", "mfr", "mfr.", "mfg",
                     "manufacturer_name", "vendor"),
    "value": ("value", "comment", "val"),
    "description": ("description", "desc", "part description"),
    "package": ("package", "footprint", "case", "package / case", "pcb footprint",
                "case/package", "size"),
    "dnp": ("dnp", "fitted", "populate", "do not populate", "dni", "mount"),
}


def _match_header(cells: list[str]) -> Optional[dict[str, int]]:
    """Column index per field when ``cells`` looks like a BOM header row."""
    found: dict[str, int] = {}
    for i, raw in enumerate(cells):
        h = re.sub(r"\s+", " ", (raw or "").strip().lower())
        h = re.sub(r"\s*\d+$", "", h) if h.startswith("manufacturer") else h
        for key, aliases in _HEADER_ALIASES.items():
            if key not in found and h in aliases:
                found[key] = i
                break
    if "designators" in found and ("mpn" in found or "value" in found
                                   or "description" in found):
        return found
    return None


def _xlsx_rows(path: Path) -> list[list[str]]:
    """The first worksheet of an .xlsx, as rows of strings, with the
    standard library only."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        sheets = sorted(n for n in z.namelist()
                        if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheets:
            return []
        root = ElementTree.fromstring(z.read(sheets[0]))
    rows: list[list[str]] = []
    for row in root.iter(f"{{{ns['m']}}}row"):
        cells: dict[int, str] = {}
        for c in row.findall("m:c", ns):
            ref = c.get("r", "")
            col = 0
            for ch in re.match(r"[A-Z]+", ref).group(0) if ref else "":
                col = col * 26 + (ord(ch) - 64)
            kind = c.get("t")
            v = c.find("m:v", ns)
            if kind == "s" and v is not None:
                text = shared[int(v.text)]
            elif kind == "inlineStr":
                text = "".join(t.text or "" for t in c.iter(f"{{{ns['m']}}}t"))
            else:
                text = v.text if v is not None and v.text else ""
            cells[max(col - 1, 0)] = text
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


def _table_rows(path: Path) -> list[list[str]]:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return _xlsx_rows(path)
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    dialect = csv.excel_tab if path.suffix.lower() in (".tsv", ".txt") and "\t" in text \
        else csv.excel
    if dialect is csv.excel:
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            pass
    return [list(r) for r in csv.reader(io.StringIO(text), dialect)]


@dataclass
class BomLine:
    designators: list[str]
    quantity: int
    mpn: str = ""
    manufacturer: str = ""
    value: str = ""
    description: str = ""
    package: str = ""
    dnp: bool = False
    row: int = 0

    @property
    def kind(self) -> Optional[str]:
        prefixes = {re.match(r"[A-Za-z]+", d).group(0).upper()
                    for d in self.designators if re.match(r"[A-Za-z]+", d)}
        kinds = {_KIND_BY_PREFIX.get(p) for p in prefixes} - {None}
        if len(kinds) == 1:
            return kinds.pop()
        text = f"{self.description} {self.value}".upper()
        if re.search(r"\bRES(ISTOR)?\b", text):
            return "resistor"
        if re.search(r"\bCAP(ACITOR)?\b", text):
            return "capacitor"
        return None


def _designators(cell: str) -> list[str]:
    out: list[str] = []
    for tok in re.split(r"[,\s;]+", cell or ""):
        m = re.fullmatch(r"([A-Za-z_]+)(\d+)\s*-\s*\1?(\d+)", tok)
        if m and int(m.group(3)) - int(m.group(2)) < 500:
            out += [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
        elif tok:
            out.append(tok)
    return out


def read_bom(path: str | Path) -> list[BomLine]:
    """Read a BOM (CSV, TSV or XLSX). The header row is found by its
    column names, so title rows above it are skipped."""
    path = Path(path)
    rows = _table_rows(path)
    header, start = None, 0
    for i, cells in enumerate(rows[:40]):
        header = _match_header(cells)
        if header:
            start = i + 1
            break
    if not header:
        raise ValueError(f"{path.name}: no header row with a designator column "
                         "and an MPN, value or description column in the first 40 rows")

    def cell(cells: list[str], key: str) -> str:
        i = header.get(key)
        return (cells[i] if i is not None and i < len(cells) else "").strip()

    lines: list[BomLine] = []
    for n, cells in enumerate(rows[start:], start=start + 1):
        des = _designators(cell(cells, "designators"))
        if not des:
            continue
        qty_text = cell(cells, "quantity")
        try:
            qty = int(float(qty_text)) if qty_text else len(des)
        except ValueError:
            qty = len(des)
        dnp_text = cell(cells, "dnp").lower()
        fitted_col = header.get("dnp") is not None and \
            rows[start - 1][header["dnp"]].strip().lower() in ("fitted", "populate", "mount")
        if fitted_col:
            dnp = dnp_text in ("no", "n", "0", "false", "not fitted", "dnp")
        else:
            dnp = dnp_text in ("yes", "y", "1", "true", "x", "dnp", "dni")
        text = " ".join(cells).upper()
        if re.search(r"\b(DNP|DNI|DNF|NOT FITTED|NO POP|NOPOP)\b", text):
            dnp = True
        lines.append(BomLine(designators=des, quantity=qty, mpn=cell(cells, "mpn"),
                             manufacturer=cell(cells, "manufacturer"),
                             value=cell(cells, "value"),
                             description=cell(cells, "description"),
                             package=cell(cells, "package"), dnp=dnp, row=n))
    return lines


# --- matching --------------------------------------------------------------------

def _first_value(texts: Iterable[str], kind: str) -> Optional[float]:
    for t in texts:
        v = _value(t, kind)
        if v is not None:
            return v
    return None


def _generic_check(line: BomLine, part: LibPart, kind: str) -> Optional[dict[str, Any]]:
    """Whether ``part`` may stand in for ``line``.

    None when the value differs (not a candidate at all). Otherwise a dict
    with ``ok``; a failed one names the rating that ruled it out in
    ``reason`` (a near miss worth showing: "1uF 0402 exists, but 10V").
    Ratings the BOM does not state are listed as unchecked."""
    text = f"{line.value} {line.description}"
    want_v = _first_value((line.value, line.description), kind)
    have_v = _first_value((part.params.get("Value", ""), part.comment.split("-")[-1],
                           part.description), kind)
    if want_v is None or have_v is None or not _close(want_v, have_v):
        return None
    checked: list[str] = ["value", "package"]
    unchecked: list[str] = []
    have_text = f"{part.comment} {part.description} " + " ".join(part.params.values())

    def compare(name: str, want: Optional[float], have: Optional[float],
                higher_ok: bool, unit: str) -> Optional[str]:
        if want is None or have is None:
            unchecked.append(name)
            return None
        ok = have >= want * 0.999 if higher_ok else have <= want * 1.001
        if ok:
            checked.append(name)
            return None
        return f"{name} {have:g}{unit} where the BOM states {want:g}{unit}"

    reasons = []
    if kind == "capacitor":
        reasons.append(compare("voltage", _quantity(text, "V"),
                               _quantity(part.params.get("Voltage Rating", "") or have_text, "V"),
                               True, "V"))
        want_d, have_d = _dielectric(text), _dielectric(
            part.params.get("Temperature Coefficient", "") or have_text)
        if not want_d or not have_d:
            unchecked.append("dielectric")
        elif DIELECTRIC_RANK.get(have_d, 99) > DIELECTRIC_RANK.get(want_d, 99):
            reasons.append(f"dielectric {have_d.upper()} where the BOM states {want_d.upper()}")
        else:
            checked.append("dielectric")
    if kind == "resistor":
        reasons.append(compare("power", _quantity(text, "W"),
                               _quantity(part.params.get("Power", "") or have_text, "W"),
                               True, "W"))
    if want_v != 0:     # a jumper has no tolerance worth comparing
        reasons.append(compare("tolerance", _tolerance_pct(text),
                               _tolerance_pct(part.params.get("Tolerance", "") or have_text),
                               False, "%"))
    reasons = [r for r in reasons if r]
    return {"ok": not reasons, "reason": "; ".join(reasons),
            "checked": checked, "unchecked": unchecked}


def _generic_rank(part: LibPart, line: BomLine) -> tuple:
    """Prefer parts already placed, then released ones, then (when the BOM
    states no tolerance) 1% resistors / 10% capacitors as the common
    default, then the lowest rating that still passed, then the name."""
    released = 0 if part.lifecycle.lower() in ("released", "approved", "production") else 1
    tol = _tolerance_pct(part.params.get("Tolerance", "") or part.comment)
    default_tol = 1.0 if line.kind == "resistor" else 10.0
    tol_cost = 0.0 if tol is None else abs(math.log(max(tol, 0.01) / default_tol))
    rating = _quantity(part.params.get("Voltage Rating", "") or part.comment, "V") \
        or _quantity(part.params.get("Power", "") or part.comment, "W") or 0.0
    return (-part.placements, released, round(tol_cost, 3), rating, part.name)


# --- packages --------------------------------------------------------------------

#: Package names that share one land-pattern family. A footprint is only a
#: candidate inside its family, with the same pin count (one more for an
#: exposed pad) and, when both state it, the same body size.
_FAMILIES = {
    "QFN": ("QFN", "VQFN", "WQFN", "UQFN", "TQFN", "LFCSP", "MLF", "MLP", "VQFNP", "HVQFN"),
    "SON": ("DFN", "SON", "WSON", "VSON", "USON", "XSON", "TDFN", "UDFN", "HVSON", "VDFN"),
    "SOT23": ("SOT23", "TSOT", "TSOT23", "SOT95P", "SC74", "SC74A", "SOT753", "SOT457"),
    "SC70": ("SC70", "SOT323", "SOT353", "SOT363", "SOT65P"),
    "SOIC": ("SOIC", "SO", "SOP127P", "SOIC127P"),
    "BGA_XILINX": ("CSG", "CLG", "CPG", "FBG", "FFG", "SBG", "SBV", "CSG"),
    "TSSOP": ("TSSOP", "HTSSOP", "TSSOP65P", "TSSOP50P"),
    "MSOP": ("MSOP", "VSSOP", "HVSSOP", "MSOP65P", "SOP65P"),
    "SSOP": ("SSOP",),
    "QFP": ("QFP", "LQFP", "TQFP", "HTQFP", "QFP50P", "QFP40P", "QFP65P", "QFP80P"),
    "BGA": ("BGA", "FBGA", "UFBGA", "TFBGA", "LFBGA", "VFBGA", "WFBGA", "CSPBGA"),
    "WLCSP": ("WLCSP", "CSP", "DSBGA"),
    "SOD": ("SOD",),
    "SOT223": ("SOT223",),
    "DPAK": ("DPAK", "TO252"),
    "D2PAK": ("D2PAK", "TO263"),
}
_FAMILY_OF = {name: ("BGA" if fam == "BGA_XILINX" else fam)
              for fam, names in _FAMILIES.items() for name in names}
#: Words that are only a package when a pin count follows them ("SO-8"),
#: never on their own ("SoC").
_NEEDS_PINS = {"SO", "CSP", "CSG", "CLG", "CPG", "FBG", "FFG", "SBG", "SBV", "MLF", "MLP"}
#: Families with an exposed pad that IPC counts as one more pin.
_EP_FAMILIES = {"QFN", "SON", "QFP"}
_FAMILY_WORD = re.compile(r"\b(" + "|".join(sorted(_FAMILY_OF, key=len, reverse=True))
                          + r")[-_ ]?(\d{1,4})?(?:[-_ ](\d{1,3}))?", re.I)


@dataclass
class Package:
    family: str
    pins: Optional[int] = None
    body: Optional[tuple[float, float]] = None

    def as_text(self) -> str:
        s = self.family + (f"-{self.pins}" if self.pins else "")
        return s + (f" {self.body[0]:g}x{self.body[1]:g}mm" if self.body else "")


def _body(text: str) -> Optional[tuple[float, float]]:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)\s*(?:[xX×]\s*\d+(?:[.,]\d+)?\s*)?mm",
                  text or "")
    if not m:
        return None
    a, b = (float(g.replace(",", ".")) for g in m.groups())
    return (min(a, b), max(a, b))


def parse_package(text: str) -> Optional[Package]:
    """The package a BOM cell or footprint description names:
    ``WQFN-24 4x4mm``, ``SOT-23-5``, ``LFCSP-8``, ``SOIC, 8-Leads, Body 4.9x3.9mm``."""
    ipc = _ipc_package(text or "")
    if ipc:
        return ipc
    t = (text or "").upper().replace("SOT-23", "SOT23").replace("SOT 23", "SOT23")
    m = None
    for cand in _FAMILY_WORD.finditer(t):
        if cand.group(1).upper() in _NEEDS_PINS and not cand.group(2):
            continue
        m = cand
        break
    if not m:
        return None
    word = m.group(1).upper()
    family = _FAMILY_OF.get(word)
    pins: Optional[int] = None
    if family == "SOT23":
        pins = int(m.group(3) or m.group(2) or 3) if word in ("SOT23", "TSOT23") \
            else (int(m.group(2)) if m.group(2) else None)
        if word in ("TSOT",) and m.group(2):
            pins = int(m.group(2))
    elif m.group(2):
        pins = int(m.group(2))
    lead = re.search(r"(\d{1,4})\s*-?\s*(?:LEADS|PINS|BALLS|PADS|TERMINALS)", t)
    if lead:
        pins = int(lead.group(1))
    return Package(family, pins, _body(text))


def _ipc_package(name: str) -> Optional[Package]:
    """IPC-7351 names: ``QFN50P400X400X80-25N``, ``SOT95P280X145-5N``,
    ``SOIC127P600X175-8N``, ``BGA144C80P12X12_1000X1000X60``."""
    m = re.search(r"(?:^|[^A-Z])([A-Z]+?)(\d+)P(\d+)X(\d+)(X\d+)?(?:_HS)?-(\d+)", name.upper())
    if m:
        word, _, a, b, third, pins = m.groups()
        fam = next((_FAMILY_OF[word[i:]] for i in range(len(word))
                    if word[i:] in _FAMILY_OF), None)
        if word.endswith("SOT"):
            fam = "SOT23" if int(m.group(2)) >= 90 else "SC70"
        if word in ("SOIC", "SOP") and int(m.group(2)) == 127:
            fam = "SOIC"
        if fam:
            body = None
            if third and fam in ("QFN", "SON", "QFP", "BGA", "WLCSP"):
                x, y = int(a) / 100, int(b) / 100
                body = (min(x, y), max(x, y))
            return Package(fam, int(pins), body)
    m = re.search(r"\bBGA(\d+)C\d+P\d+X\d+_(\d+)X(\d+)", name.upper())
    if m:
        x, y = int(m.group(2)) / 100, int(m.group(3)) / 100
        return Package("BGA", int(m.group(1)), (min(x, y), max(x, y)))
    return None


def _line_package(line: BomLine) -> Optional[Package]:
    pkg = parse_package(line.package)
    if not pkg:
        pkg = parse_package(line.description)
        if pkg and not pkg.pins:
            pkg = None      # a family word in prose is too weak a clue
    if pkg and not pkg.body:
        pkg.body = _body(line.package) or _body(line.description)
    return pkg


def _same_package(want: Package, have: Package) -> bool:
    if want.family != have.family:
        return False
    allowed = (want.pins, want.pins + 1) if want.family in _EP_FAMILIES else (want.pins,)
    if want.pins and have.pins and have.pins not in allowed:
        return False
    if want.pins and not have.pins:
        return False
    if want.body and have.body:
        return all(abs(a - b) <= 0.15 for a, b in zip(want.body, have.body))
    return True


def _footprint_candidates(line: BomLine, lib: Library, limit: int = 5) -> list[dict]:
    """Footprints of the same package family, pin count and (when both
    state it) body size. Suggestions only: the datasheet drawing decides."""
    want = _line_package(line)
    if not want:
        return []
    out: dict[str, dict] = {}
    for fp in lib.footprints:
        have = _ipc_package(fp.comment) or parse_package(fp.description) \
            or _ipc_package(fp.name)
        if have and not have.body:
            have.body = _body(fp.description)
        if have and _same_package(want, have):
            item = re.sub(r"-\d+$", "", fp.name)
            out.setdefault(item, {"item": item, "name": fp.comment,
                                  "description": fp.description,
                                  "matched": want.as_text(),
                                  "body_checked": bool(want.body and have.body)})
    ranked = sorted(out.values(), key=lambda f: (not f["body_checked"], f["item"]))
    return ranked[:limit]


_SIMPLE_SYMBOLS = {"resistor": ("RES",), "capacitor": ("CAP",), "inductor": ("IND",),
                   "ferrite": ("FERRITE", "FB", "BEAD"), "led": ("LED",),
                   "diode": ("DIODE", "DIO"), "crystal": ("XTAL", "CRYSTAL")}


def _symbol_candidates(kind: Optional[str], lib: Library, limit: int = 3) -> list[dict]:
    if kind not in _SIMPLE_SYMBOLS:
        return []
    out = []
    for s in lib.symbols:
        name = (s.comment or "").upper()
        if any(name == w or name.startswith(w + "_") or name.startswith(w + "-")
               for w in _SIMPLE_SYMBOLS[kind]):
            out.append({"item": re.sub(r"-\d+$", "", s.name), "name": s.comment,
                        "description": s.description})
    return out[:limit]


_COMPONENT_TYPE = {"resistor": "Resistor", "capacitor": "Capacitor",
                   "inductor": "Inductor", "ferrite": "Ferrite Bead", "led": "LED",
                   "diode": "Diode", "crystal": "Crystal", "ic": "Integrated Circuit",
                   "transistor": "Transistor", "connector": "Connector",
                   "switch": "Switch"}


def _queue_entry(line: BomLine, kind: Optional[str], fps: list[dict],
                 syms: list[dict]) -> dict[str, Any]:
    """One creation request in the shape ``plan_part`` takes."""
    params: dict[str, str] = {}
    if kind == "capacitor" and line.value:
        params["Capacitance"] = line.value
    elif kind == "inductor" and line.value:
        params["Inductance"] = line.value
    elif kind == "resistor" and line.value:
        params["Resistance"] = line.value
    pkg = _line_package(line)
    package = chip_size(line.package) or (pkg.as_text() if pkg else line.package)
    entry = {"mpn": line.mpn, "manufacturer": line.manufacturer,
             "description": line.description or line.value, "package": package,
             "component_type": _COMPONENT_TYPE.get(kind or "", ""),
             "parameters": params, "value": line.value,
             "designators": line.designators,
             "hint_footprints": [f["item"] for f in fps],
             "hint_symbols": [s["item"] for s in syms]}
    return entry


def match_line(line: BomLine, lib: Library) -> dict[str, Any]:
    """The tier and evidence for one BOM line."""
    kind = line.kind
    base = {"row": line.row, "designators": line.designators, "quantity": line.quantity,
            "mpn": line.mpn, "manufacturer": line.manufacturer, "value": line.value,
            "description": line.description, "package": line.package,
            "dnp": line.dnp, "kind": kind}
    key = norm_mpn(line.mpn)
    if key and key in lib.by_mpn:
        hits = lib.by_mpn[key]
        return {**base, "tier": "exact", "match": hits[0].summary(),
                "alternatives": [h.name for h in hits[1:5]],
                "evidence": f"MPN {line.mpn} is listed on {hits[0].name}"}
    if key and len(key) >= 5:
        pkg = lib.packaging_matches(key)
        if pkg:
            lib_key, suffix = pkg[0]
            hit = lib.by_mpn[lib_key][0]
            listed = next((m for _, m in hit.mpns if norm_mpn(m) == lib_key), lib_key)
            return {**base, "tier": "packaging", "match": hit.summary(),
                    "alternatives": [lib.by_mpn[k][0].name for k, _ in pkg[1:5]],
                    "evidence": f"{line.mpn} and {listed} differ only by the "
                                f"packaging suffix '{suffix}'"}
    if kind in ("resistor", "capacitor"):
        size = chip_size(line.package) or chip_size(line.description) or chip_size(line.value)
        pool = lib.generics.get((kind, size), []) if size else []
        found, near = [], []
        for part in pool:
            ev = _generic_check(line, part, kind)
            if ev is None:
                continue
            (found if ev["ok"] else near).append((part, ev))
        if found:
            found.sort(key=lambda pe: _generic_rank(pe[0], line))
            part, ev = found[0]
            rated = ", ".join(ev["checked"][2:]) or "no rating"
            return {**base, "tier": "generic", "match": part.summary(),
                    "alternatives": [p.name for p, _ in found[1:5]],
                    "candidates": len(found), "checked": ev["checked"],
                    "unchecked": ev["unchecked"],
                    "evidence": f"{kind} {size}: value and {rated} checked; not "
                                f"stated in the BOM: {', '.join(ev['unchecked']) or 'nothing'}",
                    "needs_approval": True}
        near.sort(key=lambda pe: _generic_rank(pe[0], line))
        near_misses = [{"name": p.name, "comment": p.comment, "reason": ev["reason"]}
                       for p, ev in near[:3]]
    else:
        near_misses = []
    fps = _footprint_candidates(line, lib)
    syms = _symbol_candidates(kind, lib)
    if fps:
        return {**base, "tier": "reuse_models", "footprints": fps, "symbols": syms,
                "evidence": "no component; footprints for the same package exist "
                            "(check them against the datasheet drawing)",
                "create": _queue_entry(line, kind, fps, syms)}
    evidence = "nothing in the library fits"
    if near_misses:
        evidence = (f"same value and size exist but not good enough, e.g. "
                     f"{near_misses[0]['comment']}: {near_misses[0]['reason']}")
    return {**base, "tier": "create", "symbols": syms, "near_misses": near_misses,
            "evidence": evidence + ("" if line.mpn else "; the BOM line has no MPN"),
            "create": _queue_entry(line, kind, fps, syms)}


TIERS = ("exact", "packaging", "generic", "reuse_models", "create")


def match_bom(bom: str | Path | list[BomLine], library: Library | Iterable[str | Path],
              *, include_dnp: bool = True) -> dict[str, Any]:
    """Match every line of a BOM and summarise.

    Returns ``summary`` (lines and parts per tier), ``lines`` (one result
    per BOM line, in BOM order), ``approvals`` (the generic substitutions
    to approve as one batch) and ``creation_queue`` (the requests for
    ``plan_part``, one per line in tiers ``reuse_models`` and ``create``).
    """
    lines = read_bom(bom) if isinstance(bom, (str, Path)) else list(bom)
    lib = library if isinstance(library, Library) else load_library(library)
    results = [match_line(l, lib) for l in lines if include_dnp or not l.dnp]
    summary = {t: {"lines": 0, "parts": 0} for t in TIERS}
    for r in results:
        summary[r["tier"]]["lines"] += 1
        summary[r["tier"]]["parts"] += r["quantity"]
    return {
        "library": {"components": len(lib.parts), "footprints": len(lib.footprints),
                    "symbols": len(lib.symbols), "sources": lib.sources},
        "bom_lines": len(results),
        "summary": summary,
        "lines": results,
        "approvals": [{"designators": r["designators"], "reference": r["mpn"] or r["value"],
                       "substitute": r["match"]["name"], "comment": r["match"]["comment"],
                       "unchecked": r["unchecked"]}
                      for r in results if r["tier"] == "generic"],
        "creation_queue": [r["create"] for r in results if "create" in r],
    }


def write_report_csv(result: dict[str, Any], path: str | Path) -> Path:
    """One row per BOM line, for a person to read in Excel."""
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["Row", "Designators", "Qty", "MPN", "Manufacturer", "Value",
                    "Description", "DNP", "Tier", "Library component", "Comment",
                    "Evidence", "Footprint candidates", "Symbol candidates"])
        for r in result["lines"]:
            m = r.get("match") or {}
            w.writerow([r["row"], " ".join(r["designators"]), r["quantity"], r["mpn"],
                        r["manufacturer"], r["value"], r["description"],
                        "yes" if r["dnp"] else "", r["tier"], m.get("name", ""),
                        m.get("comment", ""), r["evidence"],
                        "; ".join(f["item"] for f in r.get("footprints") or []),
                        "; ".join(s["item"] for s in r.get("symbols") or [])])
    return path
