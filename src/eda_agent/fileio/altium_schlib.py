# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 George Saliba <george.saliba@salitronic.com>
"""Headless .SchLib reader (roadmap V1: library hygiene).

An Altium ``.SchLib`` is an OLE compound document with one storage per
component (``<CompName>/Data``), whose first record is the same
``|KEY=VALUE|`` ASCII header as a schematic component (RECORD=1:
``LibReference``, ``ComponentDescription``). The rest of each Data stream is
Altium's BINARY pin format, not reverse-engineered here (same discipline as
the PcbDoc reader: no guessing a binary layout without ground truth). So this
reader covers the component *header* level, which is enough for the highest-
value library-hygiene checks (undocumented or unnamed parts).
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

_NON_COMPONENT_STREAMS = {"Storage", "FileHeader"}


def read_schlib_components(path: str | Path) -> list[dict[str, Any]]:
    """Return each library component's header ``{name, lib_reference,
    description}``.

    Enumerates the per-component storages and parses the first (ASCII)
    record of each ``Data`` stream. Raises ValueError if the file is not a
    valid SchLib OLE container.
    """
    import olefile

    path = str(path)
    if not olefile.isOleFile(path):
        raise ValueError(f"not an OLE compound file (not a .SchLib?): {path}")
    ole = olefile.OleFileIO(path)
    try:
        comp_storages = sorted(
            entry[0] for entry in ole.listdir()
            if len(entry) == 2 and entry[1] == "Data"
            and entry[0] not in _NON_COMPONENT_STREAMS
        )
        out: list[dict[str, Any]] = []
        for name in comp_storages:
            data = ole.openstream([name, "Data"]).read()
            hdr = _parse_first_record(data)
            out.append({
                "name": name,
                "lib_reference": hdr.get("LibReference", ""),
                "description": hdr.get("ComponentDescription", ""),
            })
        return out
    finally:
        ole.close()


def _parse_first_record(data: bytes) -> dict[str, str]:
    if len(data) < 4:
        return {}
    length = struct.unpack("<I", data[:4])[0]
    payload = data[4:4 + length].rstrip(b"\x00")
    text = payload.decode("latin-1", "replace")
    fields: dict[str, str] = {}
    for part in text.split("|"):
        if "=" in part:
            key, value = part.split("=", 1)
            fields[key] = value
    return fields


#: Pin electrical types by their number in the binary pin record.
PIN_ELECTRICAL = ("input", "io", "output", "open_collector", "passive", "hiz",
                  "open_emitter", "power")


def _pascal(data: bytes, at: int) -> tuple[str, int]:
    """A one-byte-length string at ``at``; (text, the offset after it)."""
    if at >= len(data):
        raise ValueError("pin record ends inside a string")
    n = data[at]
    end = at + 1 + n
    if end > len(data):
        raise ValueError("pin record ends inside a string")
    return data[at + 1:end].decode("cp1252", "replace"), end


def parse_binary_pin(data: bytes) -> dict[str, Any]:
    """One binary pin record (RECORD=2) as Altium writes it in a .SchLib.

    Layout (also what KiCad's Altium importer reads): int32 record id,
    one unknown byte, int16 owner part, byte display mode, four symbol
    bytes (inner edge, outer edge, inside, outside), the description,
    one unknown byte, byte electrical type, byte flags (bits 0-1
    orientation 0 right / 1 up / 2 left / 3 down, bit 2 hidden, bit 3
    name shown, bit 4 designator shown), int16 length, int16 x, int16 y
    (all three in units of 10 mil), int32 colour, then name, designator,
    swap group, part|&|sequence and default value as short strings.
    Location is the body end of the pin; its electrical end is
    ``length`` further along the orientation.
    """
    if len(data) < 12:
        raise ValueError("pin record too short")
    record, _u, part, mode, inner_edge, outer_edge, inside, outside = struct.unpack_from(
        "<iBhBBBBB", data, 0)
    if record != 2:
        raise ValueError(f"not a pin record (record {record})")
    description, k = _pascal(data, 12)
    if k + 14 > len(data):
        raise ValueError("pin record too short")
    electrical, flags = data[k + 1], data[k + 2]
    length, x, y, color = struct.unpack_from("<hhhI", data, k + 3)
    name, k = _pascal(data, k + 13)
    designator, k = _pascal(data, k)
    return {
        "designator": designator, "name": name, "description": description,
        "part": part, "mode": mode,
        "x": x * 10, "y": y * 10, "length": length * 10,
        "orientation": flags & 0x03, "hidden": bool(flags & 0x04),
        "show_name": bool(flags & 0x08), "show_designator": bool(flags & 0x10),
        "electrical": PIN_ELECTRICAL[electrical] if electrical < len(PIN_ELECTRICAL)
        else str(electrical),
        "color": color,
        "symbol_inner_edge": inner_edge, "symbol_outer_edge": outer_edge,
        "symbol_inside": inside, "symbol_outside": outside,
    }


def _records(data: bytes):
    """(is_binary, payload) for each record of a component Data stream: a
    uint32 header whose top byte says binary and whose low 24 bits are the
    length."""
    at = 0
    while at + 4 <= len(data):
        head = struct.unpack_from("<I", data, at)[0]
        size, binary = head & 0x00FFFFFF, bool(head >> 24)
        at += 4
        yield binary, data[at:at + size]
        at += size


def read_schlib_pins(path: str | Path) -> dict[str, dict[str, Any]]:
    """Every symbol's pins, by symbol (storage) name, read from the file
    without Altium: ``{name: {"pins": [...], "parts": n, "fractions": bool}}``.

    Pins come in mil, in the fields the bridge's pin rows use (designator,
    name, part, mode, x, y, length, orientation 0-3, hidden, electrical).
    Positions are whole multiples of 10 mil: a symbol with a ``PinFrac``
    stream also carries sub-10-mil remainders, which are not read here, so
    ``fractions`` is true and a comparison has to treat a difference below
    10 mil as unknown. ``parts`` is the PartCount of the component header
    (Altium stores one more than the parts shown).
    """
    import olefile

    path = str(path)
    if not olefile.isOleFile(path):
        raise ValueError(f"not an OLE compound file (not a .SchLib?): {path}")
    ole = olefile.OleFileIO(path)
    try:
        entries = ole.listdir()
        names = sorted({e[0] for e in entries if len(e) == 2 and e[1] == "Data"
                        and e[0] not in _NON_COMPONENT_STREAMS})
        out: dict[str, dict[str, Any]] = {}
        for name in names:
            data = ole.openstream([name, "Data"]).read()
            header = _parse_first_record(data)
            pins = [parse_binary_pin(payload) for binary, payload in _records(data)
                    if binary and len(payload) >= 4
                    and struct.unpack_from("<i", payload, 0)[0] == 2]
            try:
                parts = max(int(header.get("PartCount", "2")) - 1, 1)
            except ValueError:
                parts = 1
            out[name] = {"pins": pins, "parts": parts,
                         "fractions": [name, "PinFrac"] in entries}
        return out
    finally:
        ole.close()
