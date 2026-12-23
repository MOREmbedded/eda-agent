# SPDX-License-Identifier: Apache-2.0
"""Exports of a saved Altium design made without Altium, by altium_monkey.

altium_monkey (https://github.com/wavenumber-eng/altium_monkey) is an
AGPL-3.0 reader of Altium files; ``altium-cruncher`` (``acr``) is its
command line. eda-agent never imports either and holds none of their code:
it runs ``acr`` as a separate program that the user installs, and reads
what it writes.

Three rules keep Altium in charge of the design:

- the program gets a copy of the saved files in a folder of its own, so
  what it writes beside its input never lands beside the project;
- only the commands in ``JOBS`` run. ``acr`` can also write Altium files,
  edit projects and drive Altium; none of those is reachable from here;
- a result says which saved files it came from and when they were saved. An
  edit Altium has not saved is not in it.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Optional

from .simulation import program
from .simulation.jobs import jobs_dir, read_json, write_json

ENV = "EDA_AGENT_ALTIUM_CRUNCHER"
FEATURE = "altium-monkey"
NAMES = ("altium-cruncher", "acr")
FOLDER = "altium-monkey"

_DESIGN = (".prjpcb", ".schdoc")
_BOARD = (".prjpcb", ".pcbdoc")


@dataclass(frozen=True)
class Job:
    """One export: ``acr``'s command for it and what that takes."""

    command: str
    suffixes: tuple[str, ...]
    text: str
    #: acr's ``--format`` values; the first is the default. Empty: it has none.
    formats: tuple[str, ...] = ()
    variant: bool = False
    #: Fixed options. ``--no-cache`` keeps drawings of the design out of
    #: acr's cache folder, which is shared by every project.
    options: tuple[str, ...] = ()
    #: The file the output goes to; empty: a folder.
    file: str = ""


JOBS: dict[str, Job] = {
    "review": Job("design", (*_DESIGN, ".prjmbd"),
                  "a review bundle: summary of parts, nets and rails, BOM, notes, "
                  "connectivity, schematic and copper drawings, board and rule summaries",
                  variant=True, options=("--no-color",)),
    "bom": Job("bom", _DESIGN, "the bill of materials",
               ("csv", "json", "xlsx", "grouped-csv", "grouped-xlsx", "jlc-csv", "jlc-xlsx"),
               variant=True),
    "pick-place": Job("pnp", (".prjpcb",), "the placement list",
                      ("csv", "json", "xlsx", "jlc-cpl", "jlc-cpl-xlsx"), variant=True),
    "connectivity": Job("compile", (*_DESIGN, ".prjmbd"),
                        "the compiled nets and pins as JSON", file="connectivity.json"),
    "notes": Job("notes", _DESIGN, "the text and notes on the sheets"),
    "schematic-svg": Job("sch-svg", (*_DESIGN, ".schlib"), "one drawing per sheet or symbol",
                         options=("--no-color",)),
    "board-svg": Job("pcb-svg", _BOARD, "one drawing per board layer",
                     options=("--views", "layers", "--no-cache", "--no-color")),
    "board-picture": Job("toon", _BOARD, "a shaded picture of each side with its parts",
                         variant=True, options=("--no-cache", "--no-color")),
    "gerber": Job("gerbz", _BOARD, "Gerber and drill files",
                  options=("--no-cache", "--no-color")),
    "ipc2581": Job("ipc2581", _BOARD, "an IPC-2581B package",
                   options=("--no-cache", "--no-color")),
    "json": Job("json-dump", (*_BOARD, ".schdoc", ".schlib", ".pcblib"),
                "every record of the documents as JSON (large)"),
}

#: Files a project is read together with, next to it under the same name.
_SIDECARS = (".Annotation", ".PrjPcbStructure")
#: What the program may be handed a copy of.
_COPIED = (".schdoc", ".pcbdoc", ".harness", ".annotation", ".prjpcb", ".prjpcbstructure")


class MonkeyError(ValueError):
    """The export cannot be made; the message says why."""


def find() -> dict[str, Any]:
    """``{"available", "path", "how"}`` of the ``acr`` program."""
    named = os.environ.get(ENV, "").strip().strip('"')
    if named:
        p = Path(named).expanduser()
        for c in ([p] if p.is_file() else
                  [p / sub / f"{n}{ext}" for sub in ("", "Scripts", "bin", ".venv/Scripts",
                                                     ".venv/bin")
                   for n in NAMES for ext in (".exe", "")]):
            if c.is_file():
                return {"available": True, "path": str(c), "how": ENV}
        return {"available": False, "path": "",
                "how": f"{ENV}={named} is neither altium-cruncher nor a folder holding it"}
    for n in NAMES:
        if hit := shutil.which(n):
            return {"available": True, "path": hit, "how": "PATH"}
    return {"available": False, "path": "",
            "how": f"altium-cruncher is not on PATH; {ENV} can name it"}


def version(timeout: float = 60.0) -> str:
    """The program's version; empty when it does not say."""
    from .noconsole import no_window
    found = find()
    if not found["available"]:
        return ""
    try:
        cp = subprocess.run([found["path"], "--version"], capture_output=True, timeout=timeout,
                            stdin=subprocess.DEVNULL, env=program.child_env(), **no_window())
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"\d+\.\d+[\w.]*", program.text(cp.stdout))
    return m.group(0) if m else ""


def project_documents(project: Path) -> list[str]:
    """The documents a saved .PrjPcb or .PrjMbd names, as it names them."""
    raw = project.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    if "�" in text:
        text = raw.decode("cp1252", errors="replace")
    return [m.strip() for m in re.findall(r"(?mi)^DocumentPath=(.+?)\s*$", text)]


def _resolve(base: Path, named: str) -> Path:
    if PureWindowsPath(named).is_absolute():
        return Path(named)
    return Path(os.path.normpath(base / named.replace("\\", "/")))


def _wanted(source: Path) -> tuple[list[Path], list[str]]:
    """The saved files the export reads, and the named ones that are not there."""
    files, missing, projects = [source], [], [source]
    while projects:
        p = projects.pop()
        if p.suffix.lower() not in (".prjpcb", ".prjmbd"):
            continue
        for named in project_documents(p):
            doc = _resolve(p.parent, named)
            if doc.suffix.lower() not in (*_COPIED, ".mbsdoc", ".mbadoc") or doc in files:
                continue
            if not doc.is_file():
                missing.append(named)
                continue
            files.append(doc)
            projects.append(doc)
        files += [s for s in (p.with_suffix(x) for x in _SIDECARS)
                  if s.is_file() and s not in files]
    return files, missing


def _copy(source: Path, into: Path) -> tuple[Path, list[Path], list[str]]:
    """Copy the design with its folders kept, so its relative paths hold.
    Returns the copied source, the files copied and those left out."""
    files, left = _wanted(source)
    near = [f for f in files if f.anchor.lower() == source.anchor.lower()]
    left += [str(f) for f in files if f not in near]
    top = Path(os.path.commonpath([str(f.parent) for f in near]))
    for f in near:
        to = into / f.relative_to(top)
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, to)
        to.chmod(0o644)
    return into / source.relative_to(top), near, left


def _name(source: Path, job: str) -> str:
    stem = re.sub(r"[^\w.-]+", "_", source.stem)[:40]
    return f"{stem}-{job}-{time.strftime('%Y%m%d-%H%M%S')}"


def start(job: str, source: str, out_dir: str = "", variant: str = "",
          fmt: str = "") -> dict[str, Any]:
    """Copy the design and start the export; ``status`` follows it."""
    spec = JOBS.get(job)
    if spec is None:
        raise MonkeyError(f"no export {job!r}; there are {', '.join(JOBS)}")
    src = Path(source).expanduser()
    if not src.is_absolute() or not src.is_file():
        raise MonkeyError(f"source is the full path of a saved file; {source!r} is not one")
    if src.suffix.lower() not in spec.suffixes:
        raise MonkeyError(f"{job} reads {', '.join(spec.suffixes)}, not {src.name}")
    if fmt and fmt not in spec.formats:
        raise MonkeyError(f"{job} has the formats {', '.join(spec.formats)}" if spec.formats
                          else f"{job} has one format; leave format empty")
    if variant and not spec.variant:
        raise MonkeyError(f"{job} has no assembly variant to pick")
    if variant.startswith("-"):
        raise MonkeyError(f"{variant!r} is not a variant name")
    found = find()
    if not found["available"]:
        raise MonkeyError(found["how"])
    folder = Path(out_dir).expanduser() if out_dir else jobs_dir() / FOLDER / _name(src, job)
    if not folder.is_absolute():
        raise MonkeyError(f"out_dir is a full path, not {out_dir!r}")
    if folder.exists() and any(folder.iterdir()):
        raise MonkeyError(f"{folder} already holds files; name a new or empty folder")
    folder.mkdir(parents=True, exist_ok=True)
    run = folder / "run"
    copied, files, left = _copy(src.resolve(), run / "source")
    out = folder / "output"
    out.mkdir()
    cmd = [found["path"], spec.command, str(copied), "-o",
           str(out / spec.file if spec.file else out), *spec.options]
    if spec.formats:
        cmd += ["--format", fmt or spec.formats[0]]
    if variant:
        cmd += ["--variant", variant]
    write_json(run / "export.json", {
        "job": job, "source": str(src), "command": spec.command,
        "saved": time.strftime("%Y-%m-%d %H:%M:%S",
                               time.localtime(max(f.stat().st_mtime for f in files))),
        "files_read": len(files), "left_out": left})
    program.start(run, cmd)
    return status(str(folder))


def _files(out: Path) -> list[dict[str, Any]]:
    return [{"file": p.relative_to(out).as_posix(), "bytes": p.stat().st_size}
            for p in sorted(out.rglob("*")) if p.is_file()]


def status(folder: str, most: int = 60) -> dict[str, Any]:
    """Where an export stands, with its files once it is done."""
    top = Path(folder)
    run, out = top / "run", top / "output"
    info = read_json(run / "export.json")
    if info is None:
        raise MonkeyError(f"{folder} is not the folder of an export")
    res: dict[str, Any] = {"folder": str(top), **info}
    end = program.ended(run)
    if end["state"] == "running":
        return {**res, "state": "running", "elapsed_s": end["elapsed_s"]}
    # The copy has served; what remains is the export and its log.
    shutil.rmtree(run / "source", ignore_errors=True)
    if end["state"] != "over" or end["code"] != 0:
        return {**res, "state": "failed", "log": str(run),
                "error": f"altium-cruncher {info['command']} failed: "
                         + (end.get("error") or program.last_line(run)
                            or _last_printed(run) or "it left no message")}
    files = _files(out)
    if not files:
        return {**res, "state": "failed", "log": str(run),
                "error": f"altium-cruncher {info['command']} ended without writing a file"}
    res.update(state="done", output=str(out), files=files[:most], file_count=len(files))
    if len(files) > most:
        res["files_not_listed"] = len(files) - most
    return res


def _last_printed(run: Path) -> str:
    try:
        lines = program.text((run / "summary.json").read_bytes()).strip().splitlines()
    except OSError:
        return ""
    return lines[-1].strip() if lines else ""


def wait(folder: str, seconds: float) -> dict[str, Any]:
    """``status`` once the export is over, or after ``seconds``."""
    deadline = time.monotonic() + max(0.0, seconds)
    while (res := status(folder))["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.2)
    return res


def usable() -> Optional[str]:
    """None when the feature is installed and on, else why it is not."""
    from .features import state
    if not state.is_on(FEATURE):
        return "the altium-monkey feature is switched off (Features page)"
    found = find()
    return None if found["available"] else found["how"]
