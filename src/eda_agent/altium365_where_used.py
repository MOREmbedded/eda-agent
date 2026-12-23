# SPDX-License-Identifier: Apache-2.0
"""Where each managed part is used, over every project of an Altium 365
workspace, kept offline next to the library copy.

Asking the live service "which projects use this symbol?" means reading the
bill of materials of every variant of every project, and of every release
of every project: minutes of requests, several of them near the server's
time limit, for one answer. So it is read once into an index and answered
from there.

Per project the index holds:

* the components placed in the current design, over all its variants;
* the components in each release, with the release's date;
* or the reason it could not be read.

A BOM names component revisions. Which symbol and footprint such a
revision uses never changes, so that is read once per revision and kept:
from the scanned library when it holds the revision, else from the service
(designs often use revisions the library list no longer shows).

An answer of "not used" is only as good as what was read. So every answer
says how many projects there are, how many were read and when, and names
the ones that were not read and those without a BOM (a multi-board project
has no variants of its own). ``unused_is_certain`` is true only when neither
remains. Parts placed from outside the workspace are named too: they belong
to no workspace item, though one may be a copy of it.

Files, in ``<library database>/where_used/``: ``projects.jsonl`` (one line
per project read, the last line of a project counts), ``parts.jsonl`` (one
line per component revision) and ``meta.json``. Everything read is appended
as it arrives, so a scan that is stopped continues from there. Only reading
queries are sent.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .altium365 import Altium365Error
from .altium365_library import (_append, _read_lines, _write_json, base_item,
                                load_components, now_iso, read_meta, transient)

SUBDIR = "where_used"
#: The server gives up on a request after about 90 seconds; waiting a little
#: longer than that gets its answer instead of a client-side timeout.
REQUEST_TIMEOUT_S = 120.0
#: Tries per request; the server keeps working on a slow BOM after it
#: answered "timed out", so a later try often returns at once.
TRIES = 4
RELEASE_PAGE = 20
PART_PAGE = 20

_BOM = "bom { bomItems { component { id comment isManaged } } }"
PROJECTS_QUERY = (
    "query($ws: String!, $after: String) { desProjects(workspaceUrl: $ws, after: $after) "
    "{ pageInfo { hasNextPage endCursor } nodes { id name%s } } }")
DESIGN_QUERY = ("query($id: ID!) { desProjectById(id: $id) { id name design { "
                "variants { name " + _BOM + " } } } }")
RELEASES_QUERY = (
    "query($id: ID!, $after: String, $first: Int) { desProjectById(id: $id) { design { "
    "releases(first: $first, after: $after) { pageInfo { hasNextPage endCursor } "
    "nodes { releaseId createdAt variants { name " + _BOM + " } } } } } }")
PARTS_QUERY = ("query($ids: [ID!]!) { nodes(ids: $ids) { ... on DesComponent { id name "
               "comment details { symbols { name } footprints { name } } } } }")

Progress = Callable[[str], None]


def _now() -> float:
    return time.monotonic()


def _this_one_only(exc: BaseException) -> bool:
    """A failure that concerns the one object asked for (too slow, or the
    service cannot read it), so the rest can go on. A refused login or a
    refused query would fail every object alike and stops the scan."""
    return transient(exc) or str(exc).startswith("GraphQL errors")


class _OutOfTime(Exception):
    """The call's time budget ran out between two requests."""


class _Reader:
    """Requests with retries, against one deadline."""

    def __init__(self, session, deadline: Optional[float], pause: Callable[[float], None]):
        self.session, self.deadline, self.pause = session, deadline, pause

    def read(self, query: str, variables: dict) -> dict:
        for attempt in range(TRIES):
            if self.deadline is not None and _now() > self.deadline:
                raise _OutOfTime
            try:
                return self.session.read(query, variables, remember=False) or {}
            except Exception as exc:  # noqa: BLE001 - sorted below
                if not transient(exc) or attempt == TRIES - 1:
                    raise
                self.pause(3.0 * (attempt + 1))
        raise AssertionError("unreachable")


# --- reading -----------------------------------------------------------------

def _bom_parts(variants: Optional[Iterable[dict]]) -> tuple[set[str], int]:
    """(ids of the managed component revisions, number of parts that are
    not managed) over the BOMs of ``variants``."""
    managed: set[str] = set()
    outside: set[str] = set()
    for variant in variants or []:
        for item in ((variant or {}).get("bom") or {}).get("bomItems") or []:
            part = item.get("component") or {}
            if part.get("isManaged") and part.get("id"):
                managed.add(part["id"])
            else:
                outside.add(part.get("id") or part.get("comment") or "?")
    return managed, len(outside)


def _list_projects(reader: _Reader, workspace_url: str) -> list[dict]:
    """Every project of the workspace; ``updatedAt`` when the schema has it."""
    try:
        members = {f["name"] for f in
                   reader.session.describe_type("DesProject").get("fields") or []}
    except Altium365Error:
        members = set()
    query = PROJECTS_QUERY % (" updatedAt" if "updatedAt" in members else "")
    found: list[dict] = []
    cursor = None
    while True:
        page = reader.read(query, {"ws": workspace_url, "after": cursor}).get("desProjects")
        if page is None:
            raise Altium365Error("the workspace returned no project list; is the URL a "
                                 "workspace this login reaches?")
        found += [p for p in page.get("nodes") or [] if p and p.get("id")]
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage") or not info.get("endCursor"):
            return found
        cursor = info["endCursor"]


def _read_releases(reader: _Reader, project_id: str) -> list[dict]:
    releases: list[dict] = []
    cursor, first = None, RELEASE_PAGE
    while True:
        try:
            got = reader.read(RELEASES_QUERY, {"id": project_id, "after": cursor,
                                               "first": first})
        except Exception as exc:  # noqa: BLE001 - a smaller page may get through
            if not transient(exc) or first == 1:
                raise
            first = max(1, first // 4)
            continue
        design = ((got.get("desProjectById") or {}).get("design") or {})
        page = design.get("releases") or {}
        for node in page.get("nodes") or []:
            managed, outside = _bom_parts(node.get("variants"))
            releases.append({"id": node.get("releaseId") or "",
                             "created": node.get("createdAt") or "",
                             "parts": sorted(managed), "outside": outside})
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage") or not info.get("endCursor"):
            return releases
        cursor = info["endCursor"]


def _read_project(reader: _Reader, project: dict) -> dict:
    """The index line of one project. A failure is part of the line: the
    design and the releases are read on their own, so one that cannot be
    read does not lose the other."""
    line: dict[str, Any] = {"id": project["id"], "name": project.get("name") or "",
                            "updated": project.get("updatedAt") or "",
                            "read_at": now_iso(), "errors": {}}
    try:
        got = reader.read(DESIGN_QUERY, {"id": project["id"]}).get("desProjectById")
        if got is None:
            line["errors"]["design"] = "the service did not return the project"
        else:
            variants = (got.get("design") or {}).get("variants") or []
            managed, outside = _bom_parts(variants)
            line.update(variants=len(variants), parts=sorted(managed), outside=outside)
    except (Altium365Error, OSError) as exc:
        if not _this_one_only(exc):
            raise
        line["errors"]["design"] = str(exc)[:300]
    try:
        line["releases"] = _read_releases(reader, project["id"])
    except (Altium365Error, OSError) as exc:
        if not _this_one_only(exc):
            raise
        line["errors"]["releases"] = str(exc)[:300]
    return line


def _read_parts(reader: _Reader, ids: list[str]) -> list[dict]:
    """Name, symbols and footprints of component revisions, by id. Ids the
    service does not return come back with ``"missing": True``."""
    try:
        nodes = reader.read(PARTS_QUERY, {"ids": ids}).get("nodes") or []
    except (Altium365Error, OSError) as exc:  # one bad id fails the whole request
        if not _this_one_only(exc):
            raise
        if len(ids) == 1:
            return [{"id": ids[0], "missing": True}]
        half = len(ids) // 2
        return _read_parts(reader, ids[:half]) + _read_parts(reader, ids[half:])
    got = {}
    for node in nodes:
        if not node or not node.get("id"):
            continue
        details = node.get("details") or {}
        got[node["id"]] = {
            "id": node["id"], "name": node.get("name") or "",
            "comment": node.get("comment") or "",
            "symbols": [s.get("name") or "" for s in details.get("symbols") or []],
            "footprints": [f.get("name") or "" for f in details.get("footprints") or []]}
    return [got.get(i) or {"id": i, "missing": True} for i in ids]


# --- the index on disk -------------------------------------------------------

def _folder(db: Path) -> Path:
    return Path(db) / SUBDIR


def _project_lines(folder: Path) -> dict[str, dict]:
    return {r["id"]: r for r in _read_lines(folder / "projects.jsonl") if r.get("id")}


def _part_lines(folder: Path) -> dict[str, dict]:
    return {r["id"]: r for r in _read_lines(folder / "parts.jsonl") if r.get("id")}


def _index_meta(folder: Path) -> dict:
    try:
        meta = json.loads((folder / "meta.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _rewrite(path: Path, records: Iterable[dict]) -> None:
    from .atomicfile import replace_with_retry
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
                   "utf-8")
    replace_with_retry(tmp, path)


def _part_ids(projects: Iterable[dict]) -> set[str]:
    ids: set[str] = set()
    for p in projects:
        ids.update(p.get("parts") or [])
        for release in p.get("releases") or []:
            ids.update(release.get("parts") or [])
    return ids


def _age_hours(stamp: str) -> float:
    try:
        at = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return float("inf")
    return (datetime.now(timezone.utc) - at).total_seconds() / 3600.0


def _due(line: Optional[dict], project: dict, max_age_hours: float) -> bool:
    """Whether a project has to be read (again). ``updatedAt`` only ever
    adds a read: that every change to a design moves it is not known, so an
    unchanged stamp is not taken as proof."""
    if not line or line.get("errors"):
        return True
    if project.get("updatedAt") and project["updatedAt"] != line.get("updated"):
        return True
    return _age_hours(line.get("read_at", "")) >= max_age_hours


def scan_where_used(session, workspace_url: str, db: Path, *, workers: int = 4,
                    max_seconds: Optional[float] = 600, max_age_hours: float = 24.0,
                    progress: Progress = lambda _m: None,
                    pause: Callable[[float], None] = time.sleep) -> dict:
    """Read, or refresh, the index of ``workspace_url`` in ``db``.

    Projects read less than ``max_age_hours`` ago, unchanged and without an
    error, are kept. Returns ``{"complete": False, ...}`` when
    ``max_seconds`` ran out first; calling again continues.
    """
    import dataclasses

    url = session.permitted(workspace_url)
    config = getattr(session, "config", None)
    if dataclasses.is_dataclass(config) and config.timeout_s < REQUEST_TIMEOUT_S:
        session.config = dataclasses.replace(config, timeout_s=REQUEST_TIMEOUT_S)
    folder = _folder(db)
    folder.mkdir(parents=True, exist_ok=True)
    held = _index_meta(folder).get("workspace_url")
    if held and held != url:
        raise Altium365Error(f"{folder} is the index of {held}, not {url}")
    deadline = _now() + max_seconds if max_seconds else None
    reader = _Reader(session, deadline, pause)
    lock = threading.Lock()
    out_of_time = threading.Event()
    counts = {"projects": 0, "parts": 0}

    try:
        listed = _list_projects(reader, url)
    except _OutOfTime:
        raise Altium365Error("the time budget ran out before the project list was "
                             "read; give max_seconds more") from None
    _write_json(folder / "meta.json", {
        **_index_meta(folder), "workspace_url": url, "listed_at": now_iso(),
        "projects": [{"id": p["id"], "name": p.get("name") or ""} for p in listed]})
    known = _project_lines(folder)
    todo = [p for p in listed if _due(known.get(p["id"]), p, max_age_hours)]

    def one_project(project: dict) -> None:
        if out_of_time.is_set():
            return
        try:
            line = _read_project(reader, project)
        except _OutOfTime:
            out_of_time.set()
            return
        with lock:
            _append(folder / "projects.jsonl", line)
            counts["projects"] += 1
            progress(f"projects: {counts['projects']} of {len(todo)} read"
                     + (f" ({line['name']}: not all of it)" if line["errors"] else ""))

    workers = max(1, min(int(workers), 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in [pool.submit(one_project, p) for p in todo]:
            future.result()

    ids = {p["id"] for p in listed}
    lines = {k: v for k, v in _project_lines(folder).items() if k in ids}
    parts = _part_lines(folder)
    library = {c.get("id"): c for c in load_components(db)}
    wanted = sorted(_part_ids(lines.values()) - {k for k, v in parts.items()
                                                 if not v.get("missing")})
    for part_id in [i for i in wanted if i in library]:
        c = library[part_id]
        parts[part_id] = {"id": part_id, "name": c.get("name", ""),
                          "comment": c.get("comment", ""), "symbols": c.get("symbols") or [],
                          "footprints": c.get("footprints") or []}
        _append(folder / "parts.jsonl", parts[part_id])
    ask = [i for i in wanted if i not in library]
    batches = [ask[i:i + PART_PAGE] for i in range(0, len(ask), PART_PAGE)]

    def one_batch(batch: list[str]) -> None:
        if out_of_time.is_set():
            return
        try:
            got = _read_parts(reader, batch)
        except _OutOfTime:
            out_of_time.set()
            return
        with lock:
            for part in got:
                parts[part["id"]] = part
                _append(folder / "parts.jsonl", part)
            counts["parts"] += len(got)
            progress(f"component revisions: {counts['parts']} of {len(ask)} read")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in [pool.submit(one_batch, b) for b in batches]:
            future.result()

    complete = not out_of_time.is_set()
    if complete:
        _rewrite(folder / "projects.jsonl", lines.values())
        _rewrite(folder / "parts.jsonl", parts.values())
        _write_json(folder / "meta.json", {**_index_meta(folder), "scanned_at": now_iso()})
    answer = {"complete": complete, "index_dir": str(folder),
              "projects_read_now": counts["projects"],
              "projects_kept": len(listed) - len(todo),
              "component_revisions_read_now": counts["parts"], **coverage(db)}
    if not complete:
        answer["note"] = "the time budget ran out; call again to continue from here"
    return answer


# --- answering ---------------------------------------------------------------

def coverage(db: Path) -> dict:
    """What the index covers, and everything that keeps "not used" from
    being certain."""
    folder = _folder(db)
    meta = _index_meta(folder)
    listed = {p["id"]: p["name"] for p in meta.get("projects") or []}
    lines = {k: v for k, v in _project_lines(folder).items() if k in listed}
    parts = _part_lines(folder)
    stamps = sorted(v.get("read_at", "") for v in lines.values())
    unread = [{"project": listed[k], "why": "not read yet"} for k in listed if k not in lines]
    unread += [{"project": v["name"],
                "why": "; ".join(f"{what}: {why}" for what, why in v["errors"].items())}
               for v in lines.values() if v.get("errors")]
    no_bom = sorted(v["name"] for v in lines.values()
                    if not v.get("errors") and not v.get("variants"))
    outside = sorted(v["name"] for v in lines.values()
                     if v.get("outside") or any(r.get("outside")
                                                for r in v.get("releases") or []))
    unknown = sorted(i for i in _part_ids(lines.values())
                     if parts.get(i, {"missing": True}).get("missing"))
    return {"projects_in_workspace": len(listed),
            "projects_read": len(lines) - sum(1 for v in lines.values() if v.get("errors")),
            "oldest_read_at": stamps[0] if stamps else "",
            "projects_not_read": sorted(unread, key=lambda u: u["project"].lower()),
            "projects_without_a_bom": no_bom,
            "projects_with_parts_from_outside": outside,
            "component_revisions_unknown": len(unknown),
            "unused_is_certain": bool(listed) and not (unread or no_bom or unknown)}


def _wanted_kind(name: str, part: dict, mpns: dict[str, list[str]]) -> str:
    """How ``name`` names ``part``: "symbol", "footprint", "component" or
    "". A name without its revision matches every revision."""
    def is_it(candidate: str) -> bool:
        return bool(candidate) and name in (candidate.lower(), base_item(candidate).lower())
    if any(is_it(s) for s in part.get("symbols") or []):
        return "symbol"
    if any(is_it(f) for f in part.get("footprints") or []):
        return "footprint"
    if is_it(part.get("name", "")) or name == (part.get("comment") or "").lower():
        return "component"
    if name in mpns.get(base_item(part.get("name", "")).lower(), []):
        return "component"
    return ""


def where_used(db: Path, items: Iterable[str]) -> dict:
    """For each of ``items`` (a symbol, footprint or component name with or
    without its revision, a component's comment, or an MPN), the projects
    whose current design or releases use it. Offline."""
    folder = _folder(db)
    if not _index_meta(folder).get("projects"):
        raise Altium365Error("no where-used index yet: run altium365_scan_where_used first")
    covers = coverage(db)
    listed = {p["id"] for p in _index_meta(folder)["projects"]}
    lines = [v for k, v in _project_lines(folder).items() if k in listed]
    parts = _part_lines(folder)
    components = load_components(db)
    mpns = {(c.get("item") or base_item(c.get("name", ""))).lower():
            [m["mpn"].strip().lower() for m in c.get("manufacturer_parts") or [] if m.get("mpn")]
            for c in components}
    known_names = set()
    for c in components:
        for n in [c.get("name", ""), *(c.get("symbols") or []), *(c.get("footprints") or [])]:
            known_names.update((n.lower(), base_item(n).lower()))
    for file in ("symbols.json", "footprints.json"):
        try:
            known_names.update(x.lower() for i in json.loads(
                (Path(db) / file).read_text("utf-8")) for x in (i["name"], base_item(i["name"])))
        except (OSError, ValueError, KeyError, TypeError):
            continue

    answers = []
    for item in items:
        name = re.sub(r"\s+", " ", str(item)).strip().lower()
        if not name:
            continue
        kinds = {i: k for i, p in parts.items() if (k := _wanted_kind(name, p, mpns))}
        projects = []
        for line in sorted(lines, key=lambda v: v["name"].lower()):
            now = sorted(set(line.get("parts") or []) & set(kinds))
            released = [(r, sorted(set(r.get("parts") or []) & set(kinds)))
                        for r in line.get("releases") or []]
            released = [(r, ids) for r, ids in released if ids]
            if not now and not released:
                continue
            entry: dict[str, Any] = {"project": line["name"], "in_current_design": bool(now),
                                     "components": _named(now, parts)}
            if released:
                entry["releases"] = [{"created": r["created"][:10],
                                      "components": _named(ids, parts)}
                                     for r, ids in sorted(released,
                                                          key=lambda x: x[0]["created"])]
            projects.append(entry)
        answer: dict[str, Any] = {"item": str(item).strip(), "used": bool(projects),
                                  "matched_as": sorted(set(kinds.values())),
                                  "projects": projects}
        if not projects:
            answer["verdict"] = _verdict_unused(covers)
            if components and name not in known_names and not kinds:
                answer["note"] = ("the scanned library has no item of this name either: "
                                  "check the spelling, or refresh the library")
        answers.append(answer)
    return {"workspace_url": _index_meta(folder).get("workspace_url")
            or read_meta(db).get("workspace_url", ""),
            "items": answers, "coverage": covers}


def _verdict_unused(covers: dict) -> str:
    """What "no project found" is worth, given what was read."""
    unread, unknown = covers["projects_not_read"], covers["component_revisions_unknown"]
    if unread or unknown:
        gaps = [f"{len(unread)} projects were not read" if unread else "",
                f"{unknown} placed component revisions could not be looked up" if unknown
                else ""]
        return ("not found, but " + " and ".join(g for g in gaps if g)
                + ": do not call it unused, run altium365_scan_where_used again")
    if covers["projects_without_a_bom"]:
        return ("not used in any project or release that has a BOM; these have none, so "
                "they could not be checked: " + ", ".join(covers["projects_without_a_bom"]))
    return "not used in any project or release"


def _named(ids: Iterable[str], parts: dict[str, dict]) -> list[dict]:
    out = []
    for i in ids:
        p = parts.get(i) or {}
        out.append({"component": p.get("name", ""), "comment": p.get("comment", ""),
                    "symbols": p.get("symbols") or [],
                    "footprints": p.get("footprints") or []})
    return sorted(out, key=lambda c: c["component"])
