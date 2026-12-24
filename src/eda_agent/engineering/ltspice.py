# SPDX-License-Identifier: Apache-2.0
"""LTspice integration (Analog Devices LTspice 24, Windows).

Command line (ADI LTspice reference, analogdevicesinc.github.io/ltspice-reference):
    LTspice.exe -b <deck.cir|deck.net>    batch mode
    -netlist  convert a schematic to a netlist (batch)
A schematic is netlisted first and its netlist is run: LTspice XVII given
``-b file.asc`` waits forever, and the netlist can be screened and changed.

Waveforms are written in LTspice's binary format, which is about a tenth of the size
of ``-ascii``. LTspice compresses a binary transient unless told not to, and that
moves averages and ripple, so runs get ``.options plotwinsize=0``.
Default install paths: C:\\Program Files\\ADI\\LTspice\\LTspice.exe (system) or
%LOCALAPPDATA%\\Programs\\ADI\\LTspice\\LTspice.exe (per user). Always pass absolute paths.

Security model. Netlists may be written by an AI model, so they are treated as
untrusted input:
  * each run is executed in a fresh folder sim_root/<project>/<run_id>/;
  * .FERRET (downloads a file from a URL) is always rejected;
  * .INCLUDE/.INC/.LIB paths must resolve inside the run folder or an owner-approved
    model root; absolute paths elsewhere and '..' escapes are rejected;
  * .SAVEBIAS/.LOADBIAS/.WAVE/.BACKANNO file arguments must stay inside the run folder;
  * the process gets a hard timeout and is killed on expiry;
  * at most max_parallel simulations run at once.

The parsers are tested against files LTspice XVII wrote (tests/fixtures/ltspice,
made by scripts/ltspice_fixtures.py).
"""
from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path, PureWindowsPath

from .config import LTspicePolicy
from .errors import ExecutionTimeout, NotFound, PermissionDenied, ValidationFailed
from .ltspice_deck import prepare_deck
from .ltspice_measure import trace  # noqa: F401  (part of this module's interface)
from .ltspice_raw import RawData, parse_raw_ascii, read_raw  # noqa: F401

_INCLUDE = re.compile(r"^\s*\.(include|inc|lib)\s+(.+?)\s*$", re.I)
_FILE_DIRECTIVES = re.compile(r"^\s*\.(savebias|loadbias|wave|backanno)\b(.*)$", re.I)
_FERRET = re.compile(r"^\s*\.ferret\b", re.I)
RUN_ID = re.compile(r"run_[0-9a-f]{16}")

#: Files beside an .asc that LTspice may need to netlist it: local symbols
#: and the models they point at.
_SIBLING_EXTS = frozenset({".asc", ".asy", ".lib", ".sub", ".mod", ".inc", ".cir",
                           ".ckt", ".mdl", ".sp", ".txt", ".bjt", ".dio", ".mos",
                           ".jft", ".csv", ".pwl", ".wav"})
_MAX_MODEL_BYTES = 20 * 1024 * 1024
#: ``!.lib foo.lib`` inside an .asc TEXT line, up to the ``\n`` it may hold.
_ASC_INCLUDE = re.compile(r"!.*?\.(include|inc|lib)\s+([^\\\s]+(?:[\\/][^\\/\s]+)*)", re.I)
_MODEL_FILE_EXTS = frozenset({".lib", ".sub", ".mod", ".inc", ".cir", ".ckt", ".mdl",
                              ".sp", ".spi", ".spice", ".txt", ".bjt", ".dio", ".jft",
                              ".mos", ".ind", ".cap", ".res"})
_PLAIN_NAME = re.compile(r"[A-Za-z0-9_\-. ]{1,80}")


def copy_model_files(model_files: list[dict], dest: Path) -> list[str]:
    """Copy vendor model files into a run or export folder.

    Each entry is ``{"path": <absolute source>, "include_as": <file name>}``
    as spice_netlist.build_deck lists them. The deck includes them by that
    plain name, so they must land in the same folder; a name with a path
    in it, a missing file, a non-model extension or a 20 MB+ file is
    refused rather than copied.
    """
    copied = []
    for m in model_files:
        src = Path(str(m.get("path", "")))
        name = str(m.get("include_as") or src.name)
        if not _PLAIN_NAME.fullmatch(name) or name in (".", "..") or "/" in name \
                or "\\" in name:
            raise ValidationFailed(f"model file name {name!r} must be a plain file name")
        if Path(name).suffix.lower() not in _MODEL_FILE_EXTS:
            raise ValidationFailed(f"{name}: not a SPICE model file extension")
        if not src.is_absolute() or not src.is_file():
            raise NotFound(f"model file not found: {src}")
        if src.stat().st_size > _MAX_MODEL_BYTES:
            raise ValidationFailed(f"{src} is larger than 20 MB")
        shutil.copy2(src, dest / name)
        copied.append(name)
    return copied


# ---------------------------------------------------------------- netlist safety
def _strip_quotes(s: str) -> str:
    s = s.split(";", 1)[0].strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s.split()[0] if s.split() else s


def _inside(p: Path, roots: list[Path]) -> bool:
    rp = p.resolve()
    for r in roots:
        rr = r.resolve()
        if rp == rr or rr in rp.parents:
            return True
    return False


def check_netlist(text: str, run_dir: Path, model_roots: tuple[Path, ...]) -> list[str]:
    """Raise ValidationFailed on unsafe content; return the list of referenced model files."""
    if "\x00" in text:
        raise ValidationFailed("netlist contains NUL bytes")
    errors, refs = [], []
    allowed = [run_dir, *model_roots]
    # A "+" line continues the one above, so a path may start on it.
    logical: list[tuple[int, str]] = []
    for n, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("+") and logical:
            logical[-1] = (logical[-1][0], logical[-1][1] + " " + line.lstrip()[1:])
        else:
            logical.append((n, line))
    for n, line in logical:
        if _FERRET.match(line):
            errors.append(f"line {n}: .FERRET (network download) is not allowed")
            continue
        m = _INCLUDE.match(line)
        if m:
            target = _strip_quotes(m.group(2))
            p = Path(target)
            if target.replace("/", "\\").startswith("\\\\"):
                # Refused before anything resolves it: only looking at a share
                # sends this user's credentials to it.
                errors.append(f"line {n}: {m.group(1)} from a network share: {target}")
                continue
            bare = m.group(2).split(";", 1)[0].strip()
            if " " in bare and Path(bare).is_absolute() and _inside(Path(bare), list(model_roots)):
                target, p = bare, Path(bare)     # LTspice takes a path with spaces unquoted
            # \dir\file has a root but no drive: Windows calls it relative.
            wabs = bool(PureWindowsPath(target).root or PureWindowsPath(target).drive)
            is_abs = p.is_absolute() or wabs
            cand = p if p.is_absolute() else run_dir / p
            if is_abs or ".." in p.parts or ".." in PureWindowsPath(target).parts:
                ok = _inside(cand, allowed) if p.is_absolute() else False
                if not ok:
                    # relative names are also searched by LTspice in its own lib folders; we only allow
                    # plain names (resolved by LTspice standard libs) or paths inside allowed roots
                    errors.append(f"line {n}: {m.group(1)} path outside run folder and model roots: {target}")
                    continue
            refs.append(target)
            continue
        f = _FILE_DIRECTIVES.match(line)
        if f:
            args = f.group(2)
            for tok in re.findall(r"\"[^\"]+\"|'[^']+'|\S+\.(?:raw|wav|bias|txt)\b", args, re.I):
                raw_t = _strip_quotes(tok)
                pth = Path(raw_t)
                if pth.is_absolute() or ".." in pth.parts or PureWindowsPath(raw_t).drive or PureWindowsPath(raw_t).root:
                    errors.append(f"line {n}: .{f.group(1)} file must be a plain name inside the run folder")
    if errors:
        raise ValidationFailed("netlist rejected by safety policy", details={"errors": errors})
    return refs


# ---------------------------------------------------------------- file decoding
def read_text_auto(path: Path) -> str:
    """A text file of LTspice's: UTF-16LE, UTF-8 or the Windows code page.

    XVII writes a netlist's micro sign as the single byte B5. Read as UTF-8
    that turned ``1\u00b5`` into ``1`` and an unknown letter: one farad.
    """
    b = path.read_bytes()
    if b.startswith(b"\xff\xfe"):
        return b[2:].decode("utf-16-le", errors="replace")
    if len(b) > 3 and b[1:2] == b"\x00" and b[3:4] == b"\x00":
        return b.decode("utf-16-le", errors="replace")
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("cp1252", errors="replace")


# ---------------------------------------------------------------- log parsing
_VALUE = r"\([^()]*\)|[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?|[-+]?(?:nan|inf)\w*"
_MEAS = re.compile(rf"^\s*([A-Za-z_][\w.]*)\s*(?::\s*(.*?))?=\s*({_VALUE})"
                   r"(?:\s+(FROM|AT)\s+(\S+)(?:\s+TO\s+(\S+))?)?\s*$", re.I)
_MEAS_FAILED = re.compile(r"^\s*Measurement\s+\"?([\w.]+)\"?\s+FAIL", re.I)
_STEP = re.compile(r"^\s*\.step\s+(.+=.+)$", re.I)
_ERR = re.compile(r"(error|singular matrix|time ?step too small|failed|could not|unknown (?:subcircuit|model|parameter)|can't find)", re.I)
_WARN = re.compile(r"\bwarning\b", re.I)
_ELAPSED = re.compile(r"Total elapsed time:\s*([0-9.]+)\s*seconds", re.I)
_POLAR = re.compile(r"\(\s*([-+0-9.e]+)\s*dB\s*,\s*([-+0-9.e]+)", re.I)
_STATISTICS = frozenset({"tnom", "temp", "method", "totiter", "traniter", "tranpoints",
                         "accept", "rejected", "fillins", "solver", "size", "n-period"})


def _num(s: str) -> float | None:
    try:
        return float(s.strip().strip("()"))
    except ValueError:
        return None


def _reading(text: str) -> dict:
    """A measured value: a number, or gain and phase from an AC run."""
    polar = _POLAR.search(text)
    if polar:
        return {"value": None, "db": float(polar.group(1)), "phase_deg": float(polar.group(2))}
    return {"value": _num(text)}


def parse_log(text: str) -> dict:
    """Extract .MEAS results (single run and .STEP tables), errors, warnings, elapsed time."""
    meas: dict[str, dict] = {}
    errors, warnings, failed, steps = [], [], [], []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        i += 1
        if ln.startswith("Circuit:"):
            continue                     # the deck's title: "error amplifier" is no error
        if ln.startswith("Measurement:"):
            name = ln.split(":", 1)[1].strip()
            header = [c.strip() for c in lines[i].split("\t")] if i < len(lines) else []
            i += 1
            rows = []
            while i < len(lines) and re.match(r"^\s*\d+\s*\t", lines[i]):
                cells = [c.strip() for c in lines[i].split("\t")]
                row = {"step": int(cells[0]), **_reading(cells[1] if len(cells) > 1 else "")}
                for label, cell in zip(header[2:], cells[2:]):
                    if label.lower() in ("from", "to", "at"):
                        row[label.lower()] = _num(cell)
                rows.append(row)
                i += 1
            meas[name] = {"stepped": True, "expression": header[1] if len(header) > 1 else "",
                          "values": rows}
            continue
        step = _STEP.match(ln)
        if step:
            steps.append({k: v for k, _, v in (t.partition("=") for t in step.group(1).split())
                          if v})
            continue
        lost = _MEAS_FAILED.match(ln)
        if lost:
            failed.append(lost.group(1))
            continue
        if _WARN.search(ln):
            warnings.append(ln)
            continue
        m = _MEAS.match(ln)
        if m and m.group(1).lower() not in _STATISTICS:
            entry = {"stepped": False, "expression": (m.group(2) or "").strip(),
                     **_reading(m.group(3))}
            entry.update({"from": m.group(5), "to": m.group(6)})
            if (m.group(4) or "").upper() == "AT":
                entry["at"] = _num(m.group(5))
            meas[m.group(1)] = entry
        elif _ERR.search(ln) and "elapsed" not in ln.lower():
            # LTspice puts the offending line after one that ends in a colon.
            follow = lines[i].strip() if ln.endswith(":") and i < len(lines) else ""
            errors.append(f"{ln} {follow}".strip())
    e = _ELAPSED.search(text)
    return {"measurements": meas, "measurements_failed": failed, "steps": steps,
            "errors": errors, "warnings": warnings,
            "elapsed_s": float(e.group(1)) if e else None}


# ---------------------------------------------------------------- runner
def hidden_window_kwargs(platform: str | None = None) -> dict:
    """On Windows start LTspice with SW_HIDE so a batch run never flashes a window.

    LTspice otherwise briefly opens a visible window per run even in -b mode,
    which is disruptive when many runs fire back to back. No-op elsewhere.
    """
    import sys as _sys
    if (platform or _sys.platform) != "win32":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {"startupinfo": si, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}


def describe_raw(raw: RawData) -> dict:
    """What a waveform file holds; the values themselves for an operating point."""
    out: dict = {"plot": raw.plotname, "points": raw.points, "steps": raw.steps,
                 "traces": raw.names()[:300]}
    if len(raw.variables) > 300:
        out["traces_left_out"] = len(raw.variables) - 300
    if raw.truncated:
        out["truncated"] = True
    if raw.points and raw.has_axis:
        out["axis"] = {"name": raw.names()[0], "from": float(raw.axis[0]),
                       "to": float(raw.axis[-1])}
    elif raw.points == 1:
        out["values"] = {n: float(raw.values[k][0]) for k, n in enumerate(raw.names()[:300])}
    return out


def copy_with_references(source: Path, dest: Path) -> list[str]:
    """Copy a circuit and the files beside it that it names, and theirs in turn.

    Only named files are taken: a schematic often sits in a Downloads
    folder with thousands of others.
    """
    shutil.copy2(source, dest / source.name)
    copied = [source.name]
    waiting = {p.name: p for p in source.parent.iterdir()
               if p.suffix.lower() in _SIBLING_EXTS and p.name != source.name
               and p.is_file() and p.stat().st_size <= _MAX_MODEL_BYTES}
    texts = [read_text_auto(source).lower()]
    while texts:
        text = texts.pop()
        for line in text.splitlines():
            named = _INCLUDE.match(line) or _ASC_INCLUDE.search(line)
            rel = Path(_strip_quotes(named.group(2)).replace("\\", "/")) if named else None
            # A library in a folder below the circuit keeps its folder.
            if rel and len(rel.parts) > 1 and not rel.is_absolute() and ".." not in rel.parts \
                    and ":" not in str(rel):
                found = source.parent / rel
                if found.suffix.lower() in _MODEL_FILE_EXTS and found.is_file() \
                        and not (dest / rel).exists() and found.stat().st_size <= _MAX_MODEL_BYTES:
                    (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(found, dest / rel)
                    copied.append(rel.as_posix())
                    texts.append(read_text_auto(found).lower())
        for name, path in list(waiting.items()):
            by_stem = path.suffix.lower() in (".asy", ".asc")
            if name.lower() in text or (by_stem and path.stem.lower() in text):
                del waiting[name]
                shutil.copy2(path, dest / name)
                copied.append(name)
                texts.append(read_text_auto(path).lower())
    return copied


class LTspiceRunner:
    def __init__(self, cfg: LTspicePolicy, popen=subprocess.Popen, clock=time.monotonic):
        self.cfg = cfg
        self._popen = popen
        self._clock = clock
        self._slots = threading.BoundedSemaphore(max(1, cfg.max_parallel))

    def run_dir(self, project: str, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id):
            raise ValidationFailed("invalid run id")
        d = (self.cfg.sim_root / project / run_id).resolve()
        if self.cfg.sim_root.resolve() not in d.parents:
            raise PermissionDenied("run folder escapes sim_root")
        return d

    def argv(self, deck: Path) -> list[str]:
        return [*self.cfg.exe_prefix, self.cfg.exe, "-b", str(deck)]

    def _call(self, command: list[str], folder: Path, run_id: str,
              timeout_s: float | None) -> tuple[int, float]:
        """Run LTspice in a slot of its own; (exit code, seconds)."""
        t = timeout_s or self.cfg.timeout_s
        if not self._slots.acquire(timeout=t):
            raise ExecutionTimeout("no free LTspice slot")
        try:
            start = self._clock()
            proc = self._popen(command, cwd=str(folder), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, **hidden_window_kwargs())
            try:
                rc = proc.wait(timeout=t)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
                raise ExecutionTimeout(f"LTspice exceeded {t}s; process killed",
                                       details={"run_id": run_id})
            return rc, self._clock() - start
        finally:
            self._slots.release()

    def _new_run(self, project: str) -> tuple[str, Path]:
        run_id = "run_" + secrets.token_hex(8)
        folder = self.run_dir(project, run_id)
        folder.mkdir(parents=True)
        return run_id, folder

    def run(self, project: str, netlist_text: str | None = None, source_file: Path | None = None,
            deck_name: str = "deck.cir", timeout_s: float | None = None,
            model_files: list[dict] | None = None, changes: dict | None = None,
            sweep: dict | None = None, directives: list[str] | None = None) -> dict:
        """Simulate a netlist, or a copy of an .asc/.net/.cir file.

        ``changes`` sets parameters or part values, ``sweep`` steps them, and
        ``directives`` adds lines (see ltspice_deck.prepare_deck). A source
        file is never written to.
        """
        if (netlist_text is None) == (source_file is None):
            raise ValidationFailed("provide exactly one of netlist_text or source_file")
        if source_file is not None:
            source_file = Path(source_file)
            if source_file.suffix.lower() not in (".cir", ".net", ".sp", ".asc"):
                raise ValidationFailed("source must be .cir, .net, .sp or .asc")
            if not source_file.is_file():
                raise NotFound(f"no such file: {source_file}")
        elif not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}\.(cir|net|sp)", deck_name):
            raise ValidationFailed("deck_name must be a plain .cir/.net/.sp file name")
        if source_file is not None and source_file.suffix.lower() == ".asc":
            made = self.netlist_from_schematic(project, source_file, timeout_s)
            run_id, netlist_text = made["run_id"], made["text"]
            d = self.run_dir(project, run_id)
        else:
            run_id, d = self._new_run(project)
            if source_file is not None:
                copy_with_references(source_file, d)
                netlist_text = read_text_auto(d / source_file.name)
        copied = copy_model_files(model_files or [], d)
        text, notes = prepare_deck(netlist_text, changes=changes, sweep=sweep,
                                   directives=directives)
        refs = check_netlist(text, d, self.cfg.model_roots)
        deck = d / deck_name
        deck.write_text(text, encoding="utf-8", newline="\n")
        rc, elapsed = self._call(self.argv(deck), d, run_id, timeout_s)
        extra: dict = {"model_files_copied": copied} if copied else {}
        if notes:
            extra["deck_notes"] = notes
        return self.collect(project, run_id, deck.stem, rc=rc, wall_s=elapsed, includes=refs,
                            **extra)

    def netlist_from_schematic(self, project: str, asc: Path,
                               timeout_s: float | None = None) -> dict:
        """Have LTspice turn an .asc schematic into its netlist (``-netlist``).

        The .asc and the files it uses from its own folder are copied into a
        fresh run folder first, so LTspice writes nothing next to the
        caller's file. Returns ``run_id`` and the netlist ``text``.
        """
        asc = Path(asc)
        if asc.suffix.lower() != ".asc" or not asc.is_file():
            raise ValidationFailed("give the full path of an existing .asc schematic")
        run_id, d = self._new_run(project)
        copy_with_references(asc, d)
        target = d / asc.name
        rc, _ = self._call([*self.cfg.exe_prefix, self.cfg.exe, "-netlist", str(target)],
                           d, run_id, timeout_s)
        net = target.with_suffix(".net")
        if not net.is_file():
            raise NotFound(f"LTspice wrote no netlist (exit code {rc}); open the .asc in "
                           "LTspice to see the error", details={"run_id": run_id})
        return {"run_id": run_id, "rc": rc, "netlist_file": str(net),
                "text": read_text_auto(net)}

    def collect(self, project: str, run_id: str, stem: str | None = None, **extra) -> dict:
        """Everything a run left behind: measurements, errors, traces, operating point."""
        d = self.run_dir(project, run_id)
        if not d.exists():
            raise NotFound(f"run {run_id} not found")
        stem = stem or self._stem(d)
        log = d / f"{stem}.log"
        raws = sorted(p.name for p in d.glob(f"{stem}*.raw"))
        res = {"run_id": run_id, "project": project, "run_folder": str(d),
               "log_found": log.exists(), "raw_files": raws, **extra}
        if log.exists():
            res.update(parse_log(read_text_auto(log)))
        if f"{stem}.raw" in raws:
            try:
                res["waveforms"] = describe_raw(read_raw(d / f"{stem}.raw"))
            except ValidationFailed as exc:
                res["waveforms_problem"] = str(exc)
        res["ok"] = bool(res.get("log_found")) and not res.get("errors") and extra.get("rc", 0) == 0
        return res

    @staticmethod
    def _stem(folder: Path) -> str:
        if (folder / "deck.cir").exists():
            return "deck"
        decks = sorted(p for p in folder.iterdir()
                       if p.suffix.lower() in (".cir", ".net", ".sp", ".asc"))
        return decks[0].stem if decks else "deck"

    def open_raw(self, project: str, run_id: str, raw_file: str | None = None) -> tuple[Path, RawData]:
        """The waveforms of a run."""
        d = self.run_dir(project, run_id)
        if raw_file:
            if not re.fullmatch(r"[A-Za-z0-9_\-. ]{1,80}\.raw", raw_file):
                raise ValidationFailed("invalid raw file name")
            path = d / raw_file
        else:
            # <deck>.op.raw is the bias point and <deck>.log.raw the .MEAS table.
            path = d / f"{self._stem(d)}.raw" if d.is_dir() else d / "deck.raw"
        if not path.exists():
            raise NotFound("no .raw file for this run")
        return path, read_raw(path)

    def get_trace(self, project: str, run_id: str, name: str, raw_file: str | None = None,
                  **options) -> dict:
        path, raw = self.open_raw(project, run_id, raw_file)
        options["max_points"] = min(options.get("max_points") or self.cfg.max_points_returned,
                                    100_000)
        out = trace(raw, name, **options)
        out.update(plotname=raw.plotname, steps=raw.steps, raw_file=path.name)
        return out

    def step_values(self, project: str, run_id: str) -> list[dict]:
        """The swept parameters of each .STEP run, from the log."""
        d = self.run_dir(project, run_id)
        log = d / f"{self._stem(d)}.log"
        return parse_log(read_text_auto(log))["steps"] if log.exists() else []

    def list_runs(self, project: str, limit: int = 20) -> list[dict]:
        root = self.cfg.sim_root / project
        if not root.exists():
            return []
        runs = sorted((p for p in root.iterdir() if RUN_ID.fullmatch(p.name)), key=lambda p: p.stat().st_mtime,
                      reverse=True)[:limit]
        return [{"run_id": p.name, "started": time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                 "bytes": sum(x.stat().st_size for x in p.iterdir() if x.is_file()),
                 "files": sorted(x.name for x in p.iterdir())} for p in runs]
