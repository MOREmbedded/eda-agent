# SPDX-License-Identifier: Apache-2.0
"""Copies of library edits that only Altium holds, kept outside Altium.

An item opened for editing from a server (Altium 365) lives in Altium's
edit cache, ``%PROGRAMDATA%\\Altium\\Altium Designer {GUID}\\VaultEditCache``,
one folder per item with the document and a ``Revision.Info`` beside it.
Altium writes that document when the item is opened and on a local save,
never while it is edited: an unsaved edit exists only in Altium's memory,
and a crash takes it. A local save is no way out either, because it clears
the modified flag, Altium then closes the item without asking to Save to
Server and deletes the cache folder.

The one thing that puts an unsaved edit on disk without saving the
document is Altium's own Auto Save (Preferences > Data Management >
Backup). It writes a copy of each modified document into its recovery
folder and leaves the document modified, so the Save to Server prompt
still comes. It keeps only a few versions and overwrites them.

This module keeps the history. Each pass copies, byte for byte, every
file in the recovery folders and in the edit caches that changed since its
last copy, into ``<backup root>/<source>/<key>/<UTC time>__<file name>``
with a JSON sidecar: where it came from, its size, time, SHA-256 and, for
the edit cache, the item revision and name read from ``Revision.Info``. A
file identical to its last copy is not stored again. Nothing here opens a
document, talks to Altium or writes into Altium's folders: a restore copies
a backup into a folder of its own, for the user to open in Altium and copy
from into the item opened from the server.

Settings (machine wide, because Altium's folders are): the JSON file
``~/.eda-agent/edit_backup.json`` with ``enabled``, ``dir`` (the backup
root), ``interval_minutes``, ``keep`` (copies kept per file), ``keep_days``
and ``recovery_dirs`` (Auto Save paths besides the defaults). The variable
``EDA_AGENT_EDIT_BACKUP_DIR`` overrides ``dir``. Without a ``dir`` the
root is ``<workspace>/edit_backups``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from .atomicfile import replace_with_retry

logger = logging.getLogger("eda_agent.edit_backup")

SETTINGS_FILE = "edit_backup.json"
ENV_DIR = "EDA_AGENT_EDIT_BACKUP_DIR"

#: Folder in the backup root that Altium's Auto Save may be pointed at, so
#: the recovery copies land on the same drive as their history. It is
#: always watched.
AUTOSAVE_SUBDIR = "altium-autosave"

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "dir": "",
    "interval_minutes": 2,
    "keep": 200,
    "keep_days": 60,
    "recovery_dirs": [],
}

#: A watcher whose heartbeat is older than this many intervals is taken
#: to be gone, and another process may take over.
STALE_INTERVALS = 3

_SKIP_SUFFIXES = (".tmp", ".lck", ".lock")

#: Sidecar of each copy: the copy's name plus this.
META = ".meta.json"


# --------------------------------------------------------------- settings

def settings_path() -> Path:
    return Path.home() / ".eda-agent" / SETTINGS_FILE


def read_settings(path: Optional[Path] = None) -> dict[str, Any]:
    """The settings with defaults filled in; a missing or broken file is
    the defaults."""
    out = dict(DEFAULTS)
    try:
        stored = json.loads((path or settings_path()).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        for key in DEFAULTS:
            if key in stored:
                out[key] = stored[key]
    out["enabled"] = bool(out["enabled"])
    try:
        out["interval_minutes"] = max(0.25, float(out["interval_minutes"]))
    except (TypeError, ValueError):
        out["interval_minutes"] = DEFAULTS["interval_minutes"]
    for key in ("keep", "keep_days"):
        try:
            out[key] = max(1, int(out[key]))
        except (TypeError, ValueError):
            out[key] = DEFAULTS[key]
    dirs = out["recovery_dirs"]
    out["recovery_dirs"] = [str(d) for d in dirs] if isinstance(dirs, list) else []
    out["dir"] = str(out["dir"] or "")
    return out


def write_settings(changes: dict[str, Any], path: Optional[Path] = None) -> dict[str, Any]:
    """Merge ``changes`` into the settings file (None removes a key) and
    return the settings now in effect."""
    target = path or settings_path()
    try:
        stored = json.loads(target.read_text(encoding="utf-8-sig"))
        if not isinstance(stored, dict):
            stored = {}
    except (OSError, ValueError):
        stored = {}
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown setting: {key}")
        if value is None:
            stored.pop(key, None)
        else:
            stored[key] = value
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_text(target, json.dumps(stored, indent=2))
    return read_settings(target)


def backup_root(settings: dict[str, Any], workspace: Optional[Path] = None) -> Path:
    env = os.environ.get(ENV_DIR, "").strip()
    if env:
        return Path(env)
    if settings.get("dir"):
        return Path(settings["dir"])
    if workspace is None:
        from .config import get_config
        workspace = Path(get_config().workspace_dir)
    return Path(workspace) / "edit_backups"


# ---------------------------------------------------------------- sources

def _install_dirs(base: Optional[str]) -> list[Path]:
    if not base:
        return []
    root = Path(base) / "Altium"
    try:
        return sorted(p for p in root.glob("Altium Designer*") if p.is_dir())
    except OSError:
        return []


def edit_cache_dirs() -> list[Path]:
    """Every Altium install's edit cache that exists."""
    return [d / "VaultEditCache" for d in _install_dirs(os.environ.get("PROGRAMDATA"))
            if (d / "VaultEditCache").is_dir()]


def recovery_dirs(settings: dict[str, Any], root: Path) -> list[Path]:
    """Auto Save folders to watch: each install's default ``Recovery``
    folder, the backup root's ``altium-autosave`` folder and the ones the
    settings name. Only those that exist."""
    found: list[Path] = [d / "Recovery" for d in _install_dirs(os.environ.get("APPDATA"))]
    found.append(root / AUTOSAVE_SUBDIR)
    found.extend(Path(d) for d in settings.get("recovery_dirs", []))
    out: list[Path] = []
    seen: set[str] = set()
    for d in found:
        key = os.path.normcase(str(d))
        if key not in seen and d.is_dir():
            seen.add(key)
            out.append(d)
    return out


def parse_revision_info(path: Path) -> dict[str, str]:
    """The ``Key=Value|Key=Value`` fields of a ``Revision.Info``. The file
    starts with a few bytes before the first key; those are skipped."""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return {}
    start = text.find("VaultGUID=")
    if start < 0:
        match = re.search(r"[A-Za-z]+=", text)
        if not match:
            return {}
        start = match.start()
    fields: dict[str, str] = {}
    for part in text[start:].split("|"):
        key, sep, value = part.partition("=")
        if sep:
            fields[key.strip()] = value.strip().rstrip("\x00").strip()
    return fields


def _safe(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:120] or "_"


def _cache_entries(cache: Path) -> Iterable[tuple[Path, str, dict[str, str]]]:
    """(file, key, info) for every file under each item folder of an edit
    cache. The key is the item revision (``SYM-000111-2``) when its
    ``Revision.Info`` names one, else the cache folder's name."""
    try:
        items = sorted(p for p in cache.iterdir() if p.is_dir())
    except OSError:
        return
    for item in items:
        infos = list(item.rglob("Revision.Info"))
        info = parse_revision_info(infos[0]) if infos else {}
        key = _safe(info.get("RevisionHRID") or item.name)
        if info.get("RevisionHRID"):
            key = f"{key}__{item.name[:8]}"
        for f in sorted(item.rglob("*")):
            if f.is_file() and not f.name.lower().endswith(_SKIP_SUFFIXES):
                yield f, key, info


def _recovery_entries(folder: Path) -> Iterable[tuple[Path, str, dict[str, str]]]:
    try:
        files = sorted(p for p in folder.rglob("*") if p.is_file())
    except OSError:
        return
    for f in files:
        if f.name.lower().endswith(_SKIP_SUFFIXES):
            continue
        # Altium names its versions Document.~(1).SchLib, ~(2) ... and
        # renumbers them on each write: one history per document.
        base = re.sub(r"\.~\(\d+\)", "", f.name)
        yield f, _safe(base), {}


# ------------------------------------------------------------------ store

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_text(target: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        replace_with_retry(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _copy(src: Path, target: Path) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with open(fd, "wb") as dst, src.open("rb") as fh:
            shutil.copyfileobj(fh, dst)
        replace_with_retry(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _state_path(root: Path) -> Path:
    return root / "state.json"


def _load_state(root: Path) -> dict[str, Any]:
    try:
        state = json.loads(_state_path(root).read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _sidecars(folder: Path) -> list[Path]:
    try:
        return sorted(folder.glob("*" + META))
    except OSError:
        return []


def run_once(settings: Optional[dict[str, Any]] = None,
             root: Optional[Path] = None,
             now: Optional[datetime] = None) -> dict[str, Any]:
    """One pass: copy what changed, prune what is past the limits.
    ``{root, copied: [...], unchanged, sources, pruned, errors}``."""
    settings = settings or read_settings()
    root = Path(root) if root else backup_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    state = _load_state(root)
    seen: dict[str, Any] = state.get("files", {}) if isinstance(state.get("files"), dict) else {}
    stamp_dt = now or datetime.now(timezone.utc)
    stamp = stamp_dt.strftime("%Y%m%dT%H%M%S.%fZ")
    copied: list[dict[str, Any]] = []
    errors: list[str] = []
    unchanged = 0
    sources: list[dict[str, str]] = []

    plan: list[tuple[str, Path, str, dict[str, str]]] = []
    for cache in edit_cache_dirs():
        sources.append({"kind": "edit-cache", "path": str(cache)})
        plan.extend(("edit-cache", f, k, i) for f, k, i in _cache_entries(cache))
    for rec in recovery_dirs(settings, root):
        sources.append({"kind": "autosave", "path": str(rec)})
        plan.extend(("autosave", f, k, i) for f, k, i in _recovery_entries(rec))

    for kind, src, key, info in plan:
        try:
            st = src.stat()
        except OSError:
            continue                          # gone between listing and copying
        src_key = os.path.normcase(str(src))
        last = seen.get(src_key) or {}
        if last.get("size") == st.st_size and last.get("mtime_ns") == st.st_mtime_ns:
            unchanged += 1
            continue
        try:
            digest = _sha256(src)
        except OSError as exc:
            errors.append(f"{src}: {exc}")
            continue
        entry = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": digest}
        if last.get("sha256") == digest:
            seen[src_key] = {**last, **entry}
            unchanged += 1
            continue
        folder = root / kind / key
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{stamp}__{_safe(src.name)}"
            _copy(src, target)
            meta = {
                "source": str(src), "kind": kind, "key": key,
                "copied_utc": stamp, "bytes": st.st_size, "sha256": digest,
                "source_mtime_utc": datetime.fromtimestamp(
                    st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            }
            for field in ("RevisionHRID", "DisplayName", "VaultHRID", "ItemGUID",
                          "RevisionGUID", "Modified"):
                if info.get(field):
                    meta[field] = info[field]
            _write_text(target.with_name(target.name + META), json.dumps(meta, indent=2))
        except OSError as exc:
            errors.append(f"{src}: {exc}")
            continue
        seen[src_key] = {**entry, "backup": str(target)}
        copied.append({"source": str(src), "backup": str(target), "kind": kind, "key": key})

    pruned = prune(root, keep=settings["keep"], keep_days=settings["keep_days"],
                   now=stamp_dt)
    state["files"] = seen
    state["last_run_utc"] = stamp
    try:
        _write_text(_state_path(root), json.dumps(state, indent=1))
    except OSError as exc:
        errors.append(f"state: {exc}")
    return {"root": str(root), "copied": copied, "unchanged": unchanged,
            "sources": sources, "pruned": pruned, "errors": errors}


def prune(root: Path, keep: int, keep_days: int,
          now: Optional[datetime] = None) -> int:
    """Delete copies past the newest ``keep`` of a file AND older than
    ``keep_days``. The newest copy of each file is always kept."""
    now = now or datetime.now(timezone.utc)
    limit = now.timestamp() - keep_days * 86400
    removed = 0
    for kind in ("edit-cache", "autosave"):
        base = root / kind
        if not base.is_dir():
            continue
        for folder in base.iterdir():
            if not folder.is_dir():
                continue
            metas = _sidecars(folder)
            for meta in metas[:-keep] if len(metas) > keep else []:
                stamp = meta.name.split("__", 1)[0]
                try:
                    when = datetime.strptime(stamp, "%Y%m%dT%H%M%S.%fZ").replace(
                        tzinfo=timezone.utc).timestamp()
                except ValueError:
                    continue
                if when >= limit:
                    continue
                Path(str(meta)[:-len(META)]).unlink(missing_ok=True)
                meta.unlink(missing_ok=True)
                removed += 1
    return removed


def list_backups(root: Path, match: str = "") -> list[dict[str, Any]]:
    """Every copy, oldest first; with ``match``, only those whose key,
    source, item or name contains it (any case)."""
    needle = match.lower()
    out: list[dict[str, Any]] = []
    for kind in ("edit-cache", "autosave"):
        base = Path(root) / kind
        if not base.is_dir():
            continue
        for folder in sorted(p for p in base.iterdir() if p.is_dir()):
            for meta in _sidecars(folder):
                copy = Path(str(meta)[:-len(META)])
                if not copy.is_file():
                    continue
                try:
                    info = json.loads(meta.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                info["backup"] = str(copy)
                if needle and needle not in " ".join(
                        str(info.get(k, "")) for k in
                        ("key", "source", "RevisionHRID", "DisplayName")).lower():
                    continue
                out.append(info)
    out.sort(key=lambda i: i.get("copied_utc", ""))
    return out


def restore(backup: str | Path, root: Path, dest: Optional[Path] = None) -> dict[str, Any]:
    """Copy a backup out under its original file name into ``dest``
    (default ``<root>/restored/<UTC time>``), never over the source. The
    user opens it in Altium and copies from it into the item opened from
    the server. Raises ValueError for a path that is not a backup here or
    whose bytes no longer match."""
    copy = Path(backup)
    meta = copy.with_name(copy.name + META)
    root = Path(root).resolve()
    if root not in copy.resolve().parents or not copy.is_file() or not meta.is_file():
        raise ValueError(f"not a backup taken here: {copy}")
    info = json.loads(meta.read_text(encoding="utf-8"))
    if _sha256(copy) != info.get("sha256"):
        raise ValueError(f"{copy} does not match its recorded hash; not restored")
    if dest is None:
        dest = root / "restored" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    dest = Path(dest)
    source = Path(info.get("source", copy.name.split("__", 1)[-1]))
    name = re.sub(r"\.~\(\d+\)", "", source.name)
    target = dest / name
    for cache in edit_cache_dirs():
        if cache.resolve() in target.resolve().parents:
            raise ValueError("a restore never writes into Altium's edit cache")
    dest.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise ValueError(f"{target} exists; give another folder")
    _copy(copy, target)
    return {"restored_to": str(target), "from_backup": str(copy),
            "item": info.get("RevisionHRID", ""), "name": info.get("DisplayName", "")}


# ---------------------------------------------------------------- watcher

def _lock_path(root: Path) -> Path:
    return root / "watcher.json"


def _claim(root: Path, interval_s: float, owner: str) -> bool:
    """Take or refresh the watcher's place. One watcher per backup root on
    a machine: several servers start together, and only one copies."""
    lock = _lock_path(root)
    try:
        held = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = {}
    fresh = time.time() - float(held.get("heartbeat", 0)) < interval_s * STALE_INTERVALS
    if held.get("owner") not in (None, owner) and fresh:
        return False
    try:
        _write_text(lock, json.dumps({"owner": owner, "pid": os.getpid(),
                                      "heartbeat": time.time()}))
    except OSError:
        return False
    try:
        return json.loads(lock.read_text(encoding="utf-8")).get("owner") == owner
    except (OSError, ValueError):
        return False


def watch(stop: Optional[threading.Event] = None, settings: Optional[dict[str, Any]] = None,
          root: Optional[Path] = None, passes: Optional[int] = None,
          follow_enabled: bool = False) -> int:
    """Run passes every ``interval_minutes`` until ``stop`` is set (or
    ``passes`` have run). With ``follow_enabled`` it also stops once the
    settings file switches it off. Returns the number of passes made."""
    stop = stop or threading.Event()
    owner = f"{os.getpid()}-{threading.get_ident()}-{time.time():.0f}"
    made = 0
    while not stop.is_set():
        current = settings or read_settings()
        if follow_enabled and not current["enabled"]:
            break
        interval_s = current["interval_minutes"] * 60.0
        target = Path(root) if root else backup_root(current)
        try:
            target.mkdir(parents=True, exist_ok=True)
            if _claim(target, interval_s, owner):
                result = run_once(current, target)
                if result["copied"] or result["errors"]:
                    logger.info("edit backup: %d copied, %d errors",
                                len(result["copied"]), len(result["errors"]))
        except Exception as exc:                        # noqa: BLE001  never stop the server
            logger.warning("edit backup pass failed: %s", exc)
        made += 1
        if passes is not None and made >= passes:
            break
        stop.wait(interval_s)
    return made


def start_background(workspace: Optional[Path] = None) -> Optional[threading.Thread]:
    """Start the watcher thread when the settings enable it (the MCP
    server calls this). None when it is off."""
    settings = read_settings()
    if not settings["enabled"]:
        return None
    root = backup_root(settings, workspace)
    t = threading.Thread(target=watch, kwargs={"root": root, "follow_enabled": True},
                         name="edit-backup",
                         daemon=True)
    t.start()
    return t


def status(settings: Optional[dict[str, Any]] = None,
           root: Optional[Path] = None) -> dict[str, Any]:
    settings = settings or read_settings()
    root = Path(root) if root else backup_root(settings)
    state = _load_state(root)
    try:
        lock = json.loads(_lock_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        lock = {}
    beat = float(lock.get("heartbeat", 0))
    interval_s = settings["interval_minutes"] * 60.0
    autosave = [str(p) for p in recovery_dirs(settings, root)]
    return {
        "settings_file": str(settings_path()), "settings": settings,
        "root": str(root), "last_run_utc": state.get("last_run_utc", ""),
        "watcher_running": bool(beat) and time.time() - beat < interval_s * STALE_INTERVALS,
        "edit_caches": [str(p) for p in edit_cache_dirs()],
        "autosave_folders": autosave,
        "autosave_hint": "" if any(Path(p).is_dir() and any(Path(p).iterdir())
                                   for p in autosave) else
        ("No Auto Save copies found. Unsaved edits are only in Altium's memory "
         "until Auto Save is on: Preferences > Data Management > Backup, "
         f"'Auto save every' N minutes, Path {root / AUTOSAVE_SUBDIR}."),
    }


__all__ = ["read_settings", "write_settings", "backup_root", "edit_cache_dirs",
           "recovery_dirs", "parse_revision_info", "run_once", "prune",
           "list_backups", "restore", "watch", "start_background", "status"]
