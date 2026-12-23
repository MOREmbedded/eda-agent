# SPDX-License-Identifier: Apache-2.0
"""Exports of a saved Altium design made without Altium (altium_monkey)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from .. import altium_monkey as am

log = logging.getLogger(__name__)

_NOTE = ("Read from the files as last saved, by altium_monkey and not by Altium: an edit "
         "Altium has not saved is not in it, and Altium's own output is what a board is "
         "made from.")


def register_offline_export_tools(mcp):
    """Register the exports that need no Altium."""

    @mcp.tool()
    async def proj_export_offline(
        what: str,
        source: str,
        out_dir: str = "",
        variant: str = "",
        format: str = "",
        wait_s: float = 45.0,
    ) -> dict[str, Any]:
        """Export from a saved Altium project, sheet, board or library without Altium.

        For a design that is not open, while Altium is busy or closed, or as
        an independent reading to hold against Altium's own export. Runs
        altium-cruncher, the command line of altium_monkey, as a separate
        program the user installs, on a copy of the saved files; the design
        itself is not touched. For an open design with unsaved edits use the
        tools that ask Altium.

        Args:
            what: "review" (one folder with a summary of parts, nets and
                rails, BOM, notes, connectivity, drawings of sheets and
                copper, board and rules; read review_summary.json first),
                "bom", "pick-place", "connectivity" (nets and pins as JSON),
                "notes", "schematic-svg", "board-svg" (one drawing per
                layer), "board-picture", "gerber", "ipc2581" or "json"
                (every record; large).
            source: Full path of the saved file: .PrjPcb for any of them but
                "json" on one document; .SchDoc for review, bom,
                connectivity, notes, schematic-svg and json; .PcbDoc for
                board-svg, board-picture, gerber, ipc2581 and json; .SchLib
                for schematic-svg and json; .PcbLib for json; .PrjMbd for
                review and connectivity.
            out_dir: A new or empty folder for the result. Default: one
                under the simulation jobs folder (EDA_AGENT_SIM_JOBS).
            variant: Assembly variant, for review, bom, pick-place and
                board-picture.
            format: bom: csv, json, xlsx, grouped-csv, grouped-xlsx,
                jlc-csv or jlc-xlsx. pick-place: csv, json, xlsx, jlc-cpl
                or jlc-cpl-xlsx. Default csv.
            wait_s: How long to wait for it, up to 50 s. An export that takes
                longer goes on by itself: follow it with
                proj_export_offline_status.

        Returns:
            ``state`` (done, running or failed), ``folder``, ``output`` with
            its ``files``, ``saved`` (when the newest file read was last
            saved), ``left_out`` (documents the project names that were not
            found) and ``note``.
        """
        def run():
            why = am.usable()
            if why:
                return {"ok": False, "error": why, "feature": am.FEATURE}
            started = am.start(str(what).strip().lower(), source, out_dir, variant, format)
            return am.wait(started["folder"], min(float(wait_s), 50.0))
        return await _answer(run)

    @mcp.tool()
    async def proj_export_offline_status(folder: str) -> dict[str, Any]:
        """Where an export started by proj_export_offline stands.

        Args:
            folder: The ``folder`` proj_export_offline returned.

        Returns:
            The same fields; ``elapsed_s`` while it runs.
        """
        return await _answer(lambda: am.status(folder))


async def _answer(run) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(run)
    except (am.MonkeyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - a reply, not a traceback
        log.exception("offline export failed")
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if "ok" in res:
        return res
    return {"ok": res["state"] != "failed", **res, "note": _NOTE}
