# SPDX-License-Identifier: Apache-2.0
"""Batch component files: build and read Altium ``.CmpLib`` component sets
offline (eda_agent/cmplib.py)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional


async def _answer(work) -> dict[str, Any]:
    from ..cmplib import CmpLibError
    try:
        result = await asyncio.to_thread(work)
    except (CmpLibError, ValueError, OSError) as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, **result}


def register_cmplib_tools(mcp) -> None:

    @mcp.tool()
    async def lib_cmplib_build(reference: str, out_path: str,
                               rows: Optional[list[dict[str, Any]]] = None,
                               rows_file: str = "", database_dir: str = "",
                               workspace_url: str = "") -> dict[str, Any]:
        """Write ONE Altium component set file (.CmpLib) for a whole series
        of components, offline, so they are reviewed in the Batch Component
        Editor and saved to the server together, instead of one editor per
        component. Nothing in Altium or on the server changes.

        The reference is a .CmpLib that Altium wrote for a component of the
        SAME template (a sibling part opened for edit: its copy in Altium's
        VaultEditCache, or a backup of it). Its parameter columns, footprint
        columns, template, component type, lifecycle and naming go into the
        new file unchanged; symbol, footprint and folder GUIDs come from the
        scanned library database. Every row is checked first: unknown
        parameters, empty required ones, unknown SYM/PCC numbers or folders,
        more footprints than the reference has columns. Any problem stops
        the build and is listed.

        For edits of existing components give ``cmp`` and EVERY value (read
        the batch file Altium wrote for them with lib_cmplib_read first and
        use that file as the reference). Rescan the library before revising
        components, so the revision GUIDs are the current ones.

        Args:
            reference: Path of the reference .CmpLib.
            out_path: Where to write the new .CmpLib.
            rows: [{"folder": "Components/Integrated Circuit/Power Supply/LDO",
                "symbol": "SYM-000257", "footprints": ["PCC-000901"],
                "cmp": "CMP-00000119" (only to revise an existing one),
                "Comment": ..., "Description": ..., other parameters by name}].
                A SYM/PCC number without revision means its latest.
            rows_file: A CSV in the lib_cmplib_read layout (cmp, folder,
                symbol, footprints ";"-joined, one column per parameter).
            database_dir: The scanned library (a365_symbols.json,
                a365_footprints.json, a365_folders.json, a365_components.json).
            workspace_url: Which scanned workspace, when there are several.

        Returns:
            {components, new, revised, model_links, rows (action per row),
            written}
        """
        def work() -> dict:
            from ..cmplib import rows_from_csv, write_component_set
            from .library_patterns import _database
            items = list(rows or [])
            if rows_file.strip():
                items += rows_from_csv(rows_file.strip())
            if not items:
                raise ValueError("give rows or rows_file")
            db = _database(database_dir, workspace_url)
            return write_component_set(reference, items, db, out_path)
        return await _answer(work)

    @mcp.tool()
    async def lib_cmplib_read(path: str, csv_out: str = "") -> dict[str, Any]:
        """Read an Altium .CmpLib (one component or a batch) into rows:
        component number, folder, symbol, footprints and every parameter
        value, in the form lib_cmplib_build takes back. With csv_out, also
        write them as a CSV table to edit in Excel. Read-only.

        Args:
            path: The .CmpLib file.
            csv_out: Optional CSV path to write.

        Returns:
            {rows, parameters, required, footprint_columns, csv}
        """
        def work() -> dict:
            from ..cmplib import read_component_set, rows_to_csv
            out = read_component_set(path)
            if csv_out.strip():
                out["csv"] = rows_to_csv(out["rows"], out["parameters"], csv_out.strip())
            return out
        return await _answer(work)
