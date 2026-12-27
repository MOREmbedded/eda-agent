# SPDX-License-Identifier: Apache-2.0
"""What lib_presave_check needs besides the open item: the item as it is on
the server, and whether any project uses it.

A symbol or footprint that projects already use must keep its pins (pads)
where they are: a moved pin breaks every sheet that uses the symbol at its
next update. Checking that by hand, item by item, was missed. So the gate
compares the item open in Altium with its released revision, pin by pin,
and asks the where-used index (every project and release of the workspace)
whether a difference is allowed.

The server copy comes from one of two places:

* the server itself: Altium 365 serves the released revision of a symbol
  as a .SchLib (``desSymbolById { dataDownloadUrl }``), read here without
  Altium (fileio.altium_schlib.read_schlib_pins);
* a baseline the session took with ``lib_presave_baseline`` right after
  opening the item for edit, before changing it. Footprints use this
  only: there is no offline pad reader for a .PcbLib.

Files: downloaded copies in ``<library database>/server-copies/``,
baselines in ``<workspace>/.eda/presave-baselines/``. Only reading queries
are sent; nothing on the server changes.
"""
from __future__ import annotations

import io
import json
import re
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from .altium365 import Altium365Error
from .altium365_library import base_item
from .atomicfile import replace_with_retry

#: An Altium 365 item id with an optional revision: SYM-000132, PCC-000880-2.
ITEM_RE = re.compile(r"\b((?:SYM|PCC|CMP|A3D)-\d{4,})(?:-(\d+))?\b", re.IGNORECASE)
SYMBOL_QUERY = "query($id: ID!) { desSymbolById(id: $id) { id name dataDownloadUrl } }"
DOWNLOAD_TIMEOUT_S = 60.0


def find_item(*texts: str) -> tuple[str, str]:
    """(item, revision) named in any of ``texts`` (an argument, a library
    path, a symbol name); ("", "") when none names one."""
    for text in texts:
        match = ITEM_RE.search(str(text or ""))
        if match:
            return match.group(1).upper(), match.group(2) or ""
    return "", ""


# --- baselines taken in the session ---------------------------------------------

def _baseline_path(ws: Path, kind: str, key: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)[:120] or "item"
    return ws / ".eda" / "presave-baselines" / f"{kind}-{safe}.json"


def save_baseline(ws: Path, kind: str, key: str, items: list[dict], *,
                  library_path: str = "", replace: bool = False) -> dict:
    """Keep the pins (or pads) of an item as they are now, as its server
    copy. The first baseline of an item stays unless ``replace``: a second
    call after an edit must not move the reference."""
    path = _baseline_path(ws, kind, key)
    if path.exists() and not replace:
        old = json.loads(path.read_text("utf-8"))
        return {"saved": False, "path": str(path), "taken_at": old.get("taken_at"),
                "note": "a baseline of this item exists already and was kept; pass "
                        "replace=true only when the item was reopened from the server"}
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"kind": kind, "key": key, "library_path": library_path,
              "taken_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
              ("pins" if kind == "symbol" else "pads"): items}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1), "utf-8")
    replace_with_retry(tmp, path)
    return {"saved": True, "path": str(path), "taken_at": record["taken_at"],
            "count": len(items)}


def load_baseline(ws: Optional[Path], kind: str, key: str) -> Optional[dict]:
    if not ws or not key:
        return None
    path = _baseline_path(ws, kind, key)
    try:
        record = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    record["source"] = f"the baseline taken {record.get('taken_at', '')} ({path.name})"
    return record


# --- the released revision from Altium 365 -------------------------------------

def _revision(name: str) -> int:
    match = re.fullmatch(r".+-(\d+)", name or "")
    return int(match.group(1)) if match else 0


def symbol_record(db: Path, item: str, revision: str = "") -> Optional[dict]:
    """The scanned library's record of a symbol item: that revision when
    given, else the newest one listed."""
    try:
        records = json.loads((Path(db) / "symbols.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(records, dict):
        records = list(records.values())
    want = item.upper()
    found = [r for r in records if isinstance(r, dict)
             and base_item(str(r.get("name") or "")).upper() == want]
    if revision:
        found = [r for r in found if str(r.get("name", "")).upper() == f"{want}-{revision}"]
    return max(found, key=lambda r: _revision(str(r.get("name") or "")), default=None)


#: The symbols of the workspace, newest first is not promised: paged by cursor.
SYMBOL_LIST_QUERY = ("query($ws: String!, $after: String, $first: Int) { "
                     "desLibrary(workspaceUrl: $ws) { symbols(first: $first, after: $after) { "
                     "pageInfo { hasNextPage endCursor } nodes { id name } } } }")


def live_symbol_record(session, workspace_url: str, item: str,
                       revision: str = "") -> Optional[dict]:
    """The symbol item's record read from the server itself, for an item
    the scanned library does not list yet (made or released after the last
    scan): every symbol of the workspace is paged through, by name only."""
    from .altium365_library import PageReader
    want = item.upper()
    reader = PageReader(session, workspace_url, SYMBOL_LIST_QUERY, "symbols")
    found: list[dict] = []
    cursor: Optional[str] = None
    while True:
        page = reader.page(cursor)
        found += [n for n in page["nodes"]
                  if base_item(str(n.get("name") or "")).upper() == want]
        if not page["has_next"] or not page["nodes"]:
            break
        cursor = page["end_cursor"]
    if revision:
        found = [r for r in found if str(r.get("name", "")).upper() == f"{want}-{revision}"]
    return max(found, key=lambda r: _revision(str(r.get("name") or "")), default=None)


def _schlib_bytes(blob: bytes) -> bytes:
    """The .SchLib in a download: the file itself, or the one in a zip."""
    if blob[:2] != b"PK":
        return blob
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".schlib")]
        if not names:
            raise Altium365Error("the server's download holds no .SchLib")
        return z.read(names[0])


def fetch_server_symbol(session, db: Path, item: str, revision: str = "", *,
                        symbol_name: str = "", workspace_url: str = "",
                        urlopen: Callable = urllib.request.urlopen) -> dict:
    """The pins of a symbol item's released revision, from Altium 365.

    The item is looked up in the scanned library first and, when that does
    not list it (made after the last scan), on the server itself.
    Returns {"pins", "fractions", "source", "file"} or {"why": ...} when it
    could not be had (no such item, no download, an unreadable file).
    """
    from .fileio.altium_schlib import read_schlib_pins

    named = f"{item}{'-' + revision if revision else ''}"
    record = symbol_record(db, item, revision)
    if (not record or not record.get("id")) and workspace_url:
        record = live_symbol_record(session, workspace_url, item, revision)
    if not record or not record.get("id"):
        return {"why": f"{named} is neither in the scanned library ({db}) nor among the "
                       "workspace's symbols on the server" if workspace_url else
                       f"{named} is not in the scanned library ({db}): run "
                       "altium365_update_library, or take a baseline"}
    node = (session.read(SYMBOL_QUERY, {"id": record["id"]}, remember=False)
            or {}).get("desSymbolById") or {}
    url = node.get("dataDownloadUrl")
    name = node.get("name") or record.get("name") or item
    if not url:
        return {"why": f"the server gave no download for {name}"}
    with urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as reply:
        blob = _schlib_bytes(reply.read())
    folder = Path(db) / "server-copies"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.SchLib"
    path.write_bytes(blob)
    try:
        symbols = read_schlib_pins(path)
    except (ValueError, OSError) as exc:
        return {"why": f"the server copy {path.name} could not be read: {exc}"}
    if not symbols:
        return {"why": f"the server copy {path.name} holds no symbol"}
    chosen = symbols.get(symbol_name) if symbol_name in symbols else None
    if chosen is None:
        if len(symbols) > 1:
            return {"why": f"the server copy {path.name} holds {len(symbols)} symbols and "
                           f"none is named {symbol_name!r}"}
        chosen = next(iter(symbols.values()))
    return {"pins": chosen["pins"], "fractions": chosen["fractions"],
            "source": f"server revision {name}", "file": str(path), "revision": name}


# --- where-used -------------------------------------------------------------------

def usage_state(answer: dict) -> dict:
    """One where_used item answer (plus its coverage) as the gate's usage:
    {"state": used / unused / unknown, "projects", "verdict"}.

    "unused" only when every project with a BOM was read and no placed
    revision is unknown; multi-board projects have no BOM of their own and
    their boards are projects that were read, so they keep nothing open.
    """
    item = (answer.get("items") or [{}])[0]
    covers = answer.get("coverage") or {}
    if item.get("used"):
        names = []
        for p in item.get("projects") or []:
            where = "design" if p.get("in_current_design") else "releases only"
            names.append(f"{p.get('project')} ({where})")
        return {"state": "used", "projects": names,
                "verdict": f"used in {len(names)} project(s)"}
    if covers.get("projects_not_read") or covers.get("component_revisions_unknown"):
        return {"state": "unknown", "verdict": item.get("verdict") or "not every project read"}
    if not covers.get("projects_in_workspace"):
        return {"state": "unknown", "verdict": "the where-used index lists no project"}
    return {"state": "unused", "verdict": item.get("verdict") or "used in no project",
            "read_at": covers.get("oldest_read_at", "")}


__all__ = ["find_item", "save_baseline", "load_baseline", "symbol_record",
           "live_symbol_record",
           "fetch_server_symbol", "usage_state"]
