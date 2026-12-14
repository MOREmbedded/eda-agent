# SPDX-License-Identifier: Apache-2.0
"""Library pattern tools: learn how a scanned library is built and plan a
new part from it, offline (eda_agent/library_patterns.py)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

#: Where a workspace's own scan scripts keep their copy, relative to the
#: folder the server runs in.
WORKSPACE_DB = Path(".eda") / "library-db"

_CACHE: dict[str, tuple[float, Any, dict]] = {}


def _database(database_dir: str, workspace_url: str) -> Path:
    """The library database folder for a call: the one given, else the
    active profile's scan (the workspace's, when named), else the
    workspace's own ``.eda/library-db``."""
    if database_dir.strip():
        return Path(database_dir.strip())
    from ..altium365_library import known_databases, workspace_host
    found = known_databases()
    if workspace_url.strip():
        host = workspace_host(workspace_url)
        found = [db for db in found if db.name == host]
    if len(found) == 1:
        return found[0]
    local = Path.cwd() / WORKSPACE_DB
    if not found and local.is_dir():
        return local
    if found:
        raise ValueError("several scanned libraries (" + ", ".join(db.name for db in found)
                         + "); say which with workspace_url or database_dir")
    raise ValueError("no scanned library: run altium365_scan_library first, or pass "
                     "database_dir (a folder with components.json or a365_components.json)")


def _learned(db: Path):
    """The library and its patterns, cached until components.json changes."""
    from ..library_patterns import learn_patterns, load_library
    source = next((db / n for n in ("a365_components.json", "components.json")
                   if (db / n).is_file()), None)
    if source is None:
        raise FileNotFoundError(f"no components.json in {db}")
    stamp = source.stat().st_mtime
    cached = _CACHE.get(str(db))
    if cached and cached[0] == stamp:
        return cached[1], cached[2]
    library = load_library(db)
    patterns = learn_patterns(library)
    _CACHE[str(db)] = (stamp, library, patterns)
    return library, patterns


async def _answer(work) -> dict[str, Any]:
    try:
        result = await asyncio.to_thread(work)
    except (ValueError, OSError) as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, **result}


def register_library_pattern_tools(mcp) -> None:
    _register_batch(mcp)

    @mcp.tool()
    async def lib_learn_patterns(database_dir: str = "", workspace_url: str = "",
                                 write_report: bool = True, types: int = 12,
                                 families: int = 20) -> dict[str, Any]:
        """Learn how a scanned library is built, offline: per component
        type the folders, Comment style, Description grammar (fields that
        are parameter values shown as {Parameter}), the parameters most
        parts carry, shared symbols and footprints, package-to-footprint
        links, and MPN families with the symbol and footprint each uses.
        Run it on demand after a rescan; lib_plan_part uses the same
        patterns.

        Args:
            database_dir: The library database folder (components.json or
                a365_components.json); default: the profile's scan, else
                .eda/library-db in the workspace.
            workspace_url: Which scanned workspace, when there are several.
            write_report: Also write patterns.json and patterns.md there.
            types: Component types returned in the answer (all are written).
            families: MPN families returned in the answer.
        """
        def work() -> dict:
            from ..library_patterns import write_patterns
            db = _database(database_dir, workspace_url)
            _library, patterns = _learned(db)
            answer = {"database_dir": str(db), "counts": patterns["counts"],
                      "comment_style": patterns["comment_style"],
                      "types": dict(list(patterns["types"].items())[:max(types, 0)]),
                      "families": patterns["families"][:max(families, 0)],
                      "shared_symbols": patterns["shared_symbols"][:15],
                      "shared_footprints": patterns["shared_footprints"][:15]}
            if write_report:
                answer["written"] = write_patterns(patterns, db)
            return answer
        return await _answer(work)

    @mcp.tool()
    async def lib_plan_part(mpn: str, manufacturer: str = "", description: str = "",
                            package: str = "", component_type: str = "",
                            parameters: Optional[dict[str, str]] = None,
                            database_dir: str = "", workspace_url: str = "",
                            siblings: int = 5) -> dict[str, Any]:
        """Plan a new library part from the library's own patterns, offline,
        before creating anything. First call for every new component.

        Says whether the MPN already exists (packaging suffixes such as
        -TR, TR13 or /R7 ignored): then reuse it. Otherwise lists the
        closest parts by MPN and proposes the type, folder, symbol and
        footprint set to reuse (or "check" / "new"), the Comment, a
        Description written like the closest sibling's with this part's
        values filled in ({Parameter} or {?old text} where a value is
        still needed), and the parameters the type's parts carry. Every
        choice says why and how sure it is; confirm pinout and land
        pattern against the datasheet before reusing.

        Args:
            mpn: The manufacturer part number.
            manufacturer: The maker, to prefer its own family.
            description: A description to keep instead of a drafted one.
            package: Package or case code, e.g. "0603", "SOT-23-5", "LQFP144".
            component_type: Type path as the library writes it (e.g.
                "Inductor"); default: the closest siblings' type.
            parameters: Known values by parameter name, used to fill the
                description (e.g. {"Inductance": "33 nH"}).
            database_dir: The library database folder; see lib_learn_patterns.
            workspace_url: Which scanned workspace, when there are several.
            siblings: How many closest parts to return.
        """
        def work() -> dict:
            from ..library_patterns import plan_part
            db = _database(database_dir, workspace_url)
            library, patterns = _learned(db)
            return plan_part(library, mpn, manufacturer=manufacturer, description=description,
                             package=package, component_type=component_type,
                             parameters=parameters, patterns=patterns,
                             siblings=max(1, min(int(siblings), 20)))
        return await _answer(work)


def _register_batch(mcp) -> None:

    @mcp.tool()
    async def lib_plan_batch(parts: Optional[list[dict[str, Any]]] = None,
                             parts_file: str = "", database_dir: str = "",
                             workspace_url: str = "", out_dir: str = "") -> dict[str, Any]:
        """Plan a whole list of new parts at once, offline: lib_plan_part for
        each, sorted into the order the work goes fastest (exists, component
        only, new footprint, new symbol, both, check), with one review page.

        Args:
            parts: [{"mpn": ..., "manufacturer", "description", "package",
                "component_type", "parameters"}], other keys (refdes,
                datasheet_url...) passed through; or
            parts_file: A JSON list or a CSV/BOM with an MPN column (and
                optionally manufacturer, description, package, value,
                designator).
            database_dir: The library database; see lib_learn_patterns.
            workspace_url: Which scanned workspace, when there are several.
            out_dir: Where to write plan.json and plan.md (default: beside
                the parts file, else the database folder).

        Returns:
            {parts, counts by work kind, plans (each with ``work``),
            written}
        """
        def work() -> dict:
            from ..library_patterns import batch_markdown, plan_batch, read_parts_file
            items = list(parts or [])
            if parts_file.strip():
                items += read_parts_file(parts_file.strip())
            if not items:
                raise ValueError("give parts or parts_file")
            db = _database(database_dir, workspace_url)
            library, patterns = _learned(db)
            batch = plan_batch(library, items, patterns=patterns)
            target = Path(out_dir) if out_dir.strip() else (
                Path(parts_file).parent if parts_file.strip() else db)
            target.mkdir(parents=True, exist_ok=True)
            import json
            (target / "plan.json").write_text(json.dumps(batch, indent=1, ensure_ascii=False),
                                              "utf-8")
            (target / "plan.md").write_text(batch_markdown(batch), "utf-8")
            batch["written"] = {"json": str(target / "plan.json"),
                                "markdown": str(target / "plan.md")}
            return batch
        return await _answer(work)
