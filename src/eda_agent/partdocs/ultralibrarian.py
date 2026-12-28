# SPDX-License-Identifier: Apache-2.0
"""Ultra Librarian models: the person downloads, eda-agent files them.

Ultra Librarian's terms forbid robots and other automated access to the
site ("You may not use any robot or other automated means to access or
gather content from the Website", ultralibrarian.com/legal). So nothing
here reads, searches or downloads from Ultra Librarian. The route is:

1. :func:`open_search` opens the Ultra Librarian search for a part number
   in the person's own default browser, where they are signed in.
2. The person picks the part and clicks Download (Altium and STEP).
3. :func:`pick_up` finds that ZIP in their Downloads folder, checks it,
   unpacks its CAD files into ``<workspace>/.eda/models/<MPN>/ultralibrarian/``
   and moves the ZIP next to them, so nothing is left in Downloads.

Every member is checked by its bytes (a STEP model must carry the
ISO 10303-21 header), member paths are reduced to safe relative paths
(no ``..``, no drive letters), and the unpacked size is capped.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import webbrowser
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Optional

from .fetch import docs_root
from .files import is_step, safe_name

__all__ = ["SEARCH_URL", "TERMS_NOTE", "classify_member", "downloads_dir",
           "find_downloads", "inspect_zip", "open_search", "pick_up",
           "search_url"]

SEARCH_URL = "https://app.ultralibrarian.com/search?queryText={query}"

TERMS_NOTE = ("Ultra Librarian's terms forbid automated access, so the "
              "download is the person's click; eda-agent only files the ZIP "
              "they downloaded.")

#: Total unpacked bytes accepted from one ZIP.
MAX_UNPACKED = 300 * 1024 * 1024

#: Browsers write these while a download is still running.
_PARTIAL = (".crdownload", ".part", ".partial", ".download", ".tmp")

#: Member kinds, by extension. ``step`` is kept only when its bytes say so.
_KINDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("step", (".step", ".stp")),
    ("schlib", (".schlib",)),
    ("pcblib", (".pcblib",)),
    ("libpkg", (".libpkg",)),
    ("intlib", (".intlib",)),
    ("kicad", (".kicad_sym", ".kicad_mod", ".lib", ".dcm", ".mod")),
    ("doc", (".pdf", ".txt", ".htm", ".html")),
)

#: Kinds an Altium user wants; the rest (other CAD tools' formats) is
#: listed in the result but not unpacked.
ALTIUM_KINDS = ("step", "schlib", "pcblib", "libpkg", "intlib", "doc")


# --- opening the search in the person's browser --------------------------

def search_url(mpn: str) -> str:
    """The Ultra Librarian search page for a part number."""
    query = str(mpn or "").strip()
    if not query:
        raise ValueError("a part number is needed")
    return SEARCH_URL.format(query=urllib.parse.quote(query, safe=""))


def open_search(mpn: str, opener: Callable[[str], Any] = webbrowser.open) -> dict:
    """Open the search in the person's default browser.

    This is the same as the person typing the address: the page loads in
    their own browser session, and nothing is read back from it.
    """
    url = search_url(mpn)
    try:
        opened = bool(opener(url))
    except Exception as exc:                            # noqa: BLE001
        return {"ok": False, "url": url, "reason": f"could not open a browser: {exc}"}
    return {"ok": opened, "url": url,
            "next": "sign in if asked, open the part, click Download with "
                    "Altium Designer and STEP selected; then pick it up "
                    "(part_ul_pickup / eda-agent ul MPN --pickup)",
            **({} if opened else {"reason": "no browser could be opened; "
                                            "open the url by hand"})}


# --- where downloads land -------------------------------------------------

def downloads_dir() -> Path:
    """The person's Downloads folder.

    ``EDA_AGENT_DOWNLOADS_DIR`` wins. On Windows the Downloads known
    folder is read from the registry, because people move it off the
    system drive; else ``~/Downloads``.
    """
    env = os.environ.get("EDA_AGENT_DOWNLOADS_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if sys.platform == "win32":
        try:
            import winreg

            key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                raw, _ = winreg.QueryValueEx(
                    k, "{374DE290-123F-4565-9164-39C4925E467B}")
            return Path(os.path.expandvars(str(raw)))
        except OSError:
            pass
    return Path.home() / "Downloads"


# --- reading a ZIP --------------------------------------------------------

def _norm_mpn(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def _safe_member(name: str) -> Optional[PurePosixPath]:
    """A member path made safe to join under a folder, or None."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or ":" in p for p in parts):
        return None
    clean = [safe_name(p, fallback="_") for p in parts]
    return PurePosixPath(*clean)


def classify_member(name: str) -> str:
    """``step``, ``schlib``, ``pcblib``, ``libpkg``, ``intlib``, ``kicad``,
    ``doc`` or ``other``, from the member's extension."""
    low = name.lower()
    for kind, exts in _KINDS:
        if low.endswith(exts):
            return kind
    return "other"


def inspect_zip(path: str | os.PathLike, mpn: str = "") -> dict[str, Any]:
    """What a downloaded ZIP holds, without unpacking it.

    ``ok`` is False when the file is not a readable ZIP or holds no CAD
    file at all. ``mpn_match`` says whether the part number (letters and
    digits only, any case) appears in the ZIP's name or a member's path.
    """
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, OSError) as exc:
        return {"ok": False, "path": str(p), "reason": f"not a readable ZIP: {exc}"}
    members = [{"name": i.filename, "kind": classify_member(i.filename),
                "size": i.file_size} for i in infos]
    cad = [m for m in members if m["kind"] not in ("doc", "other")]
    want = _norm_mpn(mpn)
    blob = _norm_mpn(p.stem) + " " + " ".join(_norm_mpn(m["name"]) for m in members)
    stem = _norm_mpn(p.stem)
    ul_named = stem.startswith("UL") or "ULTRALIBRARIAN" in blob
    return {
        "ok": bool(cad), "path": str(p), "members": members,
        "kinds": sorted({m["kind"] for m in cad}),
        "mpn_match": bool(want) and want in blob,
        "ultra_librarian_name": ul_named,
        **({} if cad else {"reason": "no CAD file (STEP, SchLib, PcbLib, "
                                     "LibPkg, KiCad) in the ZIP"}),
    }


# --- finding the person's download ---------------------------------------

def find_downloads(mpn: str, folder: Optional[Path] = None,
                   since: Optional[float] = None) -> list[dict[str, Any]]:
    """ZIPs in ``folder`` that hold CAD files for ``mpn``, newest first.

    A ZIP counts when the part number appears in its name or member
    paths. ``since`` (epoch seconds) drops older files. Files a browser
    is still writing are skipped.
    """
    folder = folder or downloads_dir()
    if not folder.is_dir():
        return []
    hits = []
    for p in folder.iterdir():
        if not p.is_file() or p.suffix.lower() != ".zip":
            continue
        if any(p.name.lower().endswith(s) for s in _PARTIAL):
            continue
        mtime = p.stat().st_mtime
        if since is not None and mtime < since:
            continue
        info = inspect_zip(p, mpn)
        if info.get("ok") and info.get("mpn_match"):
            info["mtime"] = mtime
            hits.append(info)
    hits.sort(key=lambda h: h["mtime"], reverse=True)
    return hits


def _stable(path: Path, wait: float = 1.0) -> bool:
    """True when the file's size did not change over ``wait`` seconds."""
    try:
        size = path.stat().st_size
        time.sleep(wait)
        return path.stat().st_size == size
    except OSError:
        return False


# --- filing it into the workspace ----------------------------------------

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unpack(zip_path: Path, dest: Path, kinds: Iterable[str]) -> tuple[list, list]:
    keep = set(kinds)
    files, skipped = [], []
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            kind = classify_member(info.filename)
            rel = _safe_member(info.filename)
            if rel is None:
                skipped.append({"name": info.filename, "why": "unsafe path"})
                continue
            if kind not in keep:
                skipped.append({"name": info.filename, "why": f"{kind} not wanted"})
                continue
            total += info.file_size
            if total > MAX_UNPACKED:
                skipped.append({"name": info.filename, "why": "size cap reached"})
                continue
            body = zf.read(info)
            if kind == "step" and not is_step(body):
                skipped.append({"name": info.filename,
                                "why": "no ISO-10303-21 header, not a STEP model"})
                continue
            target = dest.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            files.append({"kind": kind, "path": str(target), "member": info.filename,
                          "size": len(body),
                          "sha256": hashlib.sha256(body).hexdigest()})
    return files, skipped


def pick_up(mpn: str, workspace: str | os.PathLike | None = None, *,
            zip_path: str | os.PathLike | None = None,
            downloads: str | os.PathLike | None = None,
            since: Optional[float] = None, wait_s: float = 0.0,
            poll_s: float = 2.0, kinds: Iterable[str] = ALTIUM_KINDS,
            move: bool = True) -> dict[str, Any]:
    """File the person's Ultra Librarian download for ``mpn``.

    Looks in ``downloads`` (default: the Downloads folder) for the newest
    ZIP naming the part, waiting up to ``wait_s`` seconds for it to
    appear, or takes ``zip_path`` as given. Unpacks the wanted kinds into
    ``<workspace>/.eda/models/<MPN>/ultralibrarian/``, moves the ZIP into
    that folder's ``download/`` (``move=False`` copies it), and writes
    ``ultralibrarian.json`` beside the files.
    """
    safe = safe_name(mpn, fallback="part")
    try:
        root = docs_root(workspace)
    except ValueError as exc:
        return {"ok": False, "mpn": mpn, "reason": str(exc)}
    dest = root / "models" / safe / "ultralibrarian"
    folder = Path(downloads) if downloads else downloads_dir()

    if zip_path:
        src = Path(zip_path)
        info = inspect_zip(src, mpn)
        if not info.get("ok"):
            return {"ok": False, "mpn": mpn, "reason": info.get("reason"), "zip": str(src)}
    else:
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            hits = find_downloads(mpn, folder, since)
            if hits and _stable(Path(hits[0]["path"]), 0.5):
                break
            if time.monotonic() >= deadline:
                return {"ok": False, "mpn": mpn, "downloads": str(folder),
                        "search_url": search_url(mpn),
                        "reason": f"no ZIP naming {mpn} with CAD files in "
                                  f"{folder}; download it from the search_url "
                                  "first (Altium Designer + STEP)",
                        "note": TERMS_NOTE}
            time.sleep(max(0.2, poll_s))
        info = hits[0]
        src = Path(info["path"])

    dest.mkdir(parents=True, exist_ok=True)
    files, skipped = _unpack(src, dest, kinds)
    kept_zip = dest / "download" / safe_name(src.name, fallback="download.zip")
    kept_zip.parent.mkdir(parents=True, exist_ok=True)
    zip_sha = _sha256(src)
    if src.resolve() != kept_zip.resolve():
        if move:
            shutil.move(str(src), str(kept_zip))
        else:
            shutil.copy2(str(src), str(kept_zip))
    result = {
        "ok": bool(files), "mpn": mpn, "source": "Ultra Librarian",
        "zip": str(kept_zip), "zip_from": str(src), "zip_sha256": zip_sha,
        "folder": str(dest),
        "step": [f["path"] for f in files if f["kind"] == "step"],
        "files": files, "skipped": skipped,
        "filed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "note": ("UL symbols and footprints are a reference to check against "
                 "the datasheet, not library items as they are; the STEP "
                 "model is the part to use"),
    }
    if not files:
        result["reason"] = "the ZIP held none of the wanted kinds: " + ", ".join(kinds)
    try:
        (dest / "ultralibrarian.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8")
    except OSError as exc:
        result["manifest_error"] = str(exc)
    return result
