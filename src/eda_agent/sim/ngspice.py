# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 George Saliba <george.saliba@salitronic.com>
"""Find the simulators on this machine, run ngspice, measure loop gain.

Nothing here installs anything. A missing simulator comes back as not
available with an install offer (command and source) for the caller to put
to the user; installing is the user's decision, made in the conversation.

Loop gain is measured by Middlebrook's double injection, which needs no
assumption about the impedances at the break: a voltage injection gives
Tv = -V(a)/V(b), a current injection gives Ti = -I(a)/I(b), and

    T = (Tv*Ti - 1) / (Tv + Ti + 2)

Checked in ngspice-47 on a VCVS of gain 10 behind 1k into a 9k/1k divider:
Tv = 10.1, Ti = 110, T = 9.0909, the analytic 10 * 10k / 11k.
"""

from __future__ import annotations

import cmath
import importlib.util
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from ..noconsole import no_window

#: Batch-mode executables, the console build first (it never opens a window).
NGSPICE_NAMES = ("ngspice_con", "ngspice")

INSTALL_OFFERS = {
    "ngspice": {
        "source": "https://ngspice.sourceforge.io/download.html",
        "scoop": "scoop install ngspice",
        "brew": "brew install ngspice",
        "note": "KiCad ships ngspice only as a library for its own GUI; the "
                "batch simulator is a separate install.",
    },
    "ltspice": {
        "source": "https://www.analog.com/en/resources/design-tools-and-calculators/"
                  "ltspice-simulator.html",
        "note": "free from Analog Devices; ngspice stays the first choice when "
                "both are installed",
    },
    "openems": {
        "source": "https://github.com/thliebig/openEMS-Project/releases",
        "note": "Windows builds are a zip from the release page; the Python "
                "bindings (openEMS, CSXCAD) come with it.",
    },
}


def find_ngspice() -> Optional[str]:
    """The ngspice console program: the file EDA_AGENT_NGSPICE names, else
    PATH, else Homebrew's and MacPorts' folders on macOS (which a
    GUI-started process does not have on PATH), else Scoop's shims, else
    the folders the Windows release is
    usually unzipped to (``C:\\Spice64``, ``Program Files\\Spice64``)."""
    import os
    named = os.environ.get("EDA_AGENT_NGSPICE", "").strip().strip('"')
    if named:
        p = Path(named)
        if p.is_dir():          # the folder, or its bin folder, was named
            for base in (p / "bin", p):
                for name in NGSPICE_NAMES:
                    for exe in (base / f"{name}.exe", base / name):
                        if exe.is_file():
                            return str(exe)
        elif p.is_file():
            return str(p)
    for name in NGSPICE_NAMES:
        path = shutil.which(name)
        if path:
            return path
    from ..kicad_install import which as _which_with_homebrew
    for name in NGSPICE_NAMES:
        path = _which_with_homebrew(name)     # Homebrew/MacPorts on macOS
        if path:
            return path
    shims = Path.home() / "scoop" / "shims"
    for name in NGSPICE_NAMES:
        exe = shims / f"{name}.exe"
        if exe.exists():
            return str(exe)
    if sys.platform == "win32":
        roots = [Path(os.environ.get("SystemDrive", "C:") + "\\")]
        roots += [Path(os.environ[k]) for k in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA")
                  if os.environ.get(k)]
        for root in roots:
            for name in NGSPICE_NAMES:
                exe = root / "Spice64" / "bin" / f"{name}.exe"
                if exe.is_file():
                    return str(exe)
    return None


def find_ltspice() -> Optional[str]:
    """LTspice 24 (Analog Devices) or XVII (Linear), per-user or system
    install, or the file EDA_AGENT_LTSPICE_EXE names."""
    import os
    named = os.environ.get("EDA_AGENT_LTSPICE_EXE", "")
    if named and Path(named).is_file():
        return named
    for name in ("LTspice", "XVIIx64"):
        found = shutil.which(name)
        if found:
            return found
    local = os.environ.get("LOCALAPPDATA", "")
    places = [Path(local) / "Programs" / "ADI" / "LTspice" / "LTspice.exe"] if local else []
    places += [Path(r"C:\Program Files\ADI\LTspice\LTspice.exe"),
               Path(r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe")]
    return next((str(p) for p in places if p.is_file()), None)


def ngspice_version(path: str) -> str:
    try:
        out = subprocess.run([path, "-v"], capture_output=True, text=True,
                             timeout=20, **no_window()).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return parse_ngspice_version(out)


def parse_ngspice_version(banner: str) -> str:
    """The version in ``ngspice -v``'s banner: "ngspice-47" in current
    releases, "ngspice compiled from ngspice revision 26" in old ones
    (the copy EAGLE ships)."""
    m = re.search(r"ngspice-(\d+(?:\.\d+)?)", banner) \
        or re.search(r"ngspice revision (\d+(?:\.\d+)?)", banner)
    return m.group(1) if m else ""


#: The oldest ngspice eda-agent's decks are known to need. ngspice 26
#: (shipped with EAGLE 9) ignores a deck's .control block in batch mode,
#: so nothing runs; ngspice 47 is the release the decks are checked in.
#: Releases between the two are untested; 30 is a conservative floor.
NGSPICE_MIN = 30

_VERSIONS: dict = {}


def cached_ngspice_version(path: str) -> str:
    """``ngspice_version``, asked once per file (path and modification
    time) for the life of the process."""
    try:
        key = (path, Path(path).stat().st_mtime)
    except OSError:
        return ""
    if key not in _VERSIONS:
        _VERSIONS[key] = ngspice_version(path)
    return _VERSIONS[key]


def ngspice_too_old(path: str) -> str:
    """Why the ngspice at ``path`` cannot run eda-agent's decks, or "".
    An unknown version is given the benefit of the doubt."""
    version = cached_ngspice_version(path)
    try:
        major = int(float(version))
    except ValueError:
        return ""
    if major >= NGSPICE_MIN:
        return ""
    return (f"ngspice {version} at {path} is too old: it ignores a deck's .control "
            f"block in batch mode, so its runs do nothing. eda-agent needs ngspice "
            f"{NGSPICE_MIN} or later.")


def find_usable_ngspice() -> tuple[Optional[str], str]:
    """(path, "") for an ngspice that can run eda-agent's decks, or
    (None, why not): not installed, or too old."""
    path = find_ngspice()
    if not path:
        return None, "ngspice is not installed"
    old = ngspice_too_old(path)
    return (None, old) if old else (path, "")


def _which_brew() -> Optional[str]:
    from ..kicad_install import which
    return which("brew")


def simulator_backends() -> dict:
    """Which simulators are here, with versions, and offers for the rest."""
    found = find_ngspice()
    ng, too_old = find_usable_ngspice() if found else (None, "")
    lt = find_ltspice()
    from ..kicad_install import bundled_ngspice_libraries
    kicad_dll = bundled_ngspice_libraries()
    ems_exe = shutil.which("openEMS")
    ems_py = all(importlib.util.find_spec(m) is not None
                 for m in ("openEMS", "CSXCAD"))
    report = {
        "ngspice": {"available": bool(ng), "path": ng or found or "",
                    "version": ngspice_version(ng or found) if (ng or found) else "",
                    **({"too_old": too_old} if too_old else {}),
                    "kicad_library_only": kicad_dll if not ng else []},
        # Runs a deck when asked for, or when ngspice is not installed
        # (design_simulate_deck); ngspice comes first when both are here.
        "ltspice": {"available": bool(lt), "path": lt or ""},
        "openems": {"available": bool(ems_exe or ems_py),
                    "path": ems_exe or "", "python_bindings": ems_py},
    }
    offers = {}
    for name, entry in report.items():
        if not entry["available"]:
            offer = dict(INSTALL_OFFERS[name])
            if name == "ngspice" and not shutil.which("scoop"):
                offer.pop("scoop", None)
            if name == "ngspice" and not _which_brew():
                offer.pop("brew", None)
            offers[name] = offer
    if offers:
        report["install_offers"] = offers
        report["install_policy"] = (
            "nothing is installed without the user's approval in the "
            "conversation; a missing simulator never fails a design")
    return report


def run_deck(deck: str, outputs: tuple[str, ...] = (), timeout: float = 120,
             ngspice: Optional[str] = None) -> dict:
    """Run a deck in batch mode in a scratch folder; return the text of the
    files its .control block writes (``outputs``) with the log."""
    if ngspice:
        exe, why = ngspice, ngspice_too_old(ngspice)
        exe = None if why else exe
    else:
        exe, why = find_usable_ngspice()
    if not exe:
        return {"ok": False, "reason": why or "ngspice is not installed",
                "install_offer": INSTALL_OFFERS["ngspice"]}
    from .deck_runner import unsafe_control     # it imports this module
    refused = unsafe_control(deck, Path(tempfile.gettempdir()))
    if refused:
        return {"ok": False, "reason": "the deck was not run", "problems": refused}
    with tempfile.TemporaryDirectory(prefix="eda_ngspice_") as tmp:
        (Path(tmp) / "deck.cir").write_text(deck, encoding="utf-8")
        try:
            proc = subprocess.run([exe, "-b", "deck.cir"], cwd=tmp,
                                  capture_output=True, text=True,
                                  timeout=timeout, **no_window())
        except subprocess.TimeoutExpired:
            return {"ok": False, "reason": f"ngspice ran past {timeout:g} s"}
        files = {}
        for name in outputs:
            f = Path(tmp) / name
            if f.exists():
                files[name] = f.read_text(encoding="utf-8", errors="replace")
        log = proc.stdout + proc.stderr
        errors = [ln.strip() for ln in log.splitlines()
                  if re.match(r"\s*(error|Error|ERROR)\b", ln)]
        ok = proc.returncode == 0 and all(n in files for n in outputs)
        return {"ok": ok, "returncode": proc.returncode, "files": files,
                "errors": errors, "log_tail": log.strip().splitlines()[-15:]}


def parse_wrdata_complex(text: str) -> tuple[list[float], list[complex]]:
    """``wrdata`` of one complex vector: frequency, real, imaginary."""
    freqs, values = [], []
    for line in text.splitlines():
        cols = line.split()
        if len(cols) >= 3:
            freqs.append(float(cols[0]))
            values.append(complex(float(cols[1]), float(cols[2])))
    return freqs, values


def _unwrap(degrees: list[float]) -> list[float]:
    out, offset = [], 0.0
    for i, d in enumerate(degrees):
        if i:
            step = d + offset - out[-1]
            if step > 180:
                offset -= 360
            elif step < -180:
                offset += 360
        out.append(d + offset)
    return out


def _cross(freqs, ys, level):
    """First frequency where ys falls through ``level``, log-interpolated."""
    for i in range(1, len(ys)):
        if ys[i - 1] >= level > ys[i]:
            t = (ys[i - 1] - level) / (ys[i - 1] - ys[i])
            lf = math.log10(freqs[i - 1]) + t * (
                math.log10(freqs[i]) - math.log10(freqs[i - 1]))
            return 10 ** lf, t, i
    return None


def stability_margins(freqs: list[float], gain: list[complex]) -> dict:
    """Crossover, phase margin and gain margin of a loop gain T(f), with T
    positive at low frequency for negative feedback."""
    mag_db = [20 * math.log10(max(abs(g), 1e-30)) for g in gain]
    phase = _unwrap([math.degrees(cmath.phase(g)) for g in gain])
    out = {"dc_gain_db": round(mag_db[0], 2) if mag_db else None}
    c = _cross(freqs, mag_db, 0.0)
    if c:
        fc, t, i = c
        ph = phase[i - 1] + t * (phase[i] - phase[i - 1])
        out.update(crossover_hz=fc, phase_margin_deg=round(180 + ph, 1))
    else:
        out["crossover_hz"] = None
        out["note"] = ("no 0 dB crossing in the sweep" if mag_db and mag_db[0] > 0
                       else "the loop gain is below 1 at the lowest frequency")
    g = _cross(freqs, phase, -180.0)
    if g:
        f180, t, i = g
        m = mag_db[i - 1] + t * (mag_db[i] - mag_db[i - 1])
        out.update(phase_180_hz=f180, gain_margin_db=round(-m, 1))
    return out


def loop_gain(netlist: str, driver_node: str, load_node: str,
              f_start: float = 1.0, f_stop: float = 100e6,
              points_per_decade: int = 40, timeout: float = 120,
              ngspice: Optional[str] = None) -> dict:
    """Loop gain at a break between ``driver_node`` (the output that drives
    the loop) and ``load_node`` (everything it drives). The netlist must
    already have the driver's pin on ``driver_node`` and the rest of the
    net on ``load_node``; the injection joins them."""
    inject = (f"Vlg_i {driver_node} lg_m DC 0 AC 1\n"
              f"Vlg_s lg_m {load_node} DC 0\n"
              f"Ilg_i 0 lg_m DC 0 AC 0\n")
    sweep = f"ac dec {points_per_decade} {f_start:g} {f_stop:g}"
    control = (".control\n"
               f"{sweep}\n"
               f"let tv = -v({driver_node})/v({load_node})\n"
               "alter Vlg_i acmag=0\n"
               "alter Ilg_i acmag=1\n"
               f"{sweep}\n"
               "let ti = -ac2.i(vlg_i)/ac2.i(vlg_s)\n"
               "let tvv = ac1.tv\n"
               "let t = (tvv*ti - 1)/(tvv + ti + 2)\n"
               "wrdata loopgain.txt t\n"
               ".endc\n")
    body = netlist.rstrip()
    if body.lower().endswith(".end"):
        body = body[:-4].rstrip()
    deck = f"{body}\n* loop-gain injection\n{inject}{control}.end\n"
    run = run_deck(deck, outputs=("loopgain.txt",), timeout=timeout,
                   ngspice=ngspice)
    if not run.get("ok"):
        return {"ok": False, **{k: v for k, v in run.items() if k != "files"}}
    freqs, gain = parse_wrdata_complex(run["files"]["loopgain.txt"])
    return {"ok": True, "method": "Middlebrook double injection",
            "points": len(freqs), **stability_margins(freqs, gain),
            "freqs": freqs, "gain": gain}
