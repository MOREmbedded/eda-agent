# SPDX-License-Identifier: Apache-2.0
"""part_get_pinout: a part's pin list from a machine-readable source
(eda_agent/partdocs/pinouts.py) instead of a datasheet PDF."""
from __future__ import annotations

import asyncio
from typing import Any


def register_pinout_tools(mcp) -> None:

    @mcp.tool()
    async def part_get_pinout(mpn: str = "", file: str = "",
                              functions: bool = True) -> dict[str, Any]:
        """A part's full pin list from a machine-readable source, for
        building a symbol or checking one (lib_verify_item pin_table).
        Use it before reading pin tables out of a datasheet PDF.

        STM32 MPNs are looked up in ST's open pin data (the STM32CubeMX
        database on GitHub), fetched once and cached: every pin's
        position (ball for BGA), name, type and alternate functions. For
        other parts pass ``file``: an AMD/Xilinx package pinout file
        (``xc7z020clg400pkg.txt``), a BSDL file, a CubeMX XML, or a CSV
        with a pin number and a name column.

        Args:
            mpn: An STM32 MPN, e.g. "STM32H7S3L8H6" (packaging suffix ok).
            file: A pinout file on disk instead.
            functions: Include each pin's alternate functions.

        Returns:
            {ok, source, part, package, reference/url (STM32), summary
            {pins, types, repeated_names, shared_numbers}, pins [{number,
            name, type, functions, bank}], pin_table [{number, name}]}
        """
        from ..partdocs import pinouts

        def work() -> dict:
            if file.strip():
                result = pinouts.parse_file(file.strip())
            elif mpn.strip().upper().startswith("STM32"):
                result = pinouts.stm32_pinout(mpn.strip())
            else:
                raise LookupError("give an STM32 MPN, or a pinout file (Xilinx package "
                                  "file, BSDL, CubeMX XML or CSV) for other parts")
            if not functions:
                for p in result["pins"]:
                    p.pop("functions", None)
            return {**result, "summary": pinouts.summary(result),
                    "pin_table": pinouts.pin_table(result)}
        try:
            return {"ok": True, **await asyncio.to_thread(work)}
        except (LookupError, ValueError, OSError) as exc:
            return {"ok": False, "reason": str(exc)}
