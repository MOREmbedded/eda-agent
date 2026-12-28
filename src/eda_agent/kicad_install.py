# SPDX-License-Identifier: Apache-2.0
"""Where KiCad is installed, on Windows, macOS and Linux.

One place answers "which kicad-cli", "which Python has pcbnew" and "where
are the shipped libraries", so the converter, the library search and the
simulator report do not each carry their own Windows-only guess.

The layouts, newest version first in every list:

* Windows: ``<root>\\KiCad\\<version>\\bin\\kicad-cli.exe``, Python as
  ``python.exe`` beside it, libraries under ``share\\kicad``. Roots are
  Program Files, Program Files (x86) and the per-user
  ``%LOCALAPPDATA%\\Programs``.
* macOS: an application bundle, ``/Applications/KiCad/KiCad.app`` from
  the official disk image and from ``brew install --cask kicad``, or a
  copy in ``~/Applications``. ``kicad-cli`` is in ``Contents/MacOS``,
  the Python that imports pcbnew is the bundled framework's
  ``python3``, and the libraries are in ``Contents/SharedSupport``. The
  version comes from the bundle's ``Info.plist``.
* Linux: the distribution's ``/usr/bin/kicad-cli`` with the system
  ``python3`` (which is the one built against pcbnew), libraries under
  ``/usr/share/kicad`` (searched by the KiCad library provider).

A program started by a macOS app (Claude Desktop, an IDE) inherits
launchd's PATH, ``/usr/bin:/bin:/usr/sbin:/sbin``, which has no Homebrew
folder in it. ``extra_bin_dirs`` names those folders so a lookup that
falls back to PATH can still find a Homebrew ``ngspice``.

The roots are module-level tuples so ``pytest --bare-machine`` can blank
them and so tests can point them at a fake tree.
"""
from __future__ import annotations

import glob
import os
import plistlib
import re
import shutil
import sys
from pathlib import Path
from typing import Optional

__all__ = ["mac_app_bundles", "installed_kicad_clis", "kicad_python",
           "bundled_ngspice_libraries", "extra_bin_dirs",
           "which"]


def _windows_roots() -> tuple[str, ...]:
    roots = [os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "KiCad"),
             os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                          "KiCad")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(os.path.join(local, "Programs", "KiCad"))
    return tuple(roots)


#: Folders holding KiCad's Windows version folders (10.0, 9.0, ...).
WINDOWS_ROOTS: tuple[str, ...] = _windows_roots() if sys.platform == "win32" else ()

#: Glob patterns for KiCad application bundles on macOS. The official
#: image puts KiCad.app inside a "KiCad" folder; people who drag only
#: the app across get /Applications/KiCad.app; a second version is often
#: kept beside the first as "KiCad 9" or "KiCad-nightly".
MAC_APP_GLOBS: tuple[str, ...] = (
    "/Applications/KiCad.app",
    "/Applications/KiCad*/KiCad.app",
    "~/Applications/KiCad.app",
    "~/Applications/KiCad*/KiCad.app",
) if sys.platform == "darwin" else ()

#: Where Linux packages put kicad-cli when it is not on PATH.
LINUX_CLIS: tuple[str, ...] = (
    "/usr/bin/kicad-cli",
    "/usr/local/bin/kicad-cli",
) if sys.platform.startswith("linux") else ()

#: Folders a GUI-started process on macOS does not have on PATH.
MAC_EXTRA_BIN: tuple[str, ...] = (
    "/opt/homebrew/bin",      # Homebrew on Apple silicon
    "/usr/local/bin",         # Homebrew on Intel, and hand installs
    "/opt/local/bin",         # MacPorts
) if sys.platform == "darwin" else ()


def _version_tuple(text: str) -> tuple[int, ...]:
    """"9.0.6" -> (9, 0, 6); text with no number sorts last."""
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:4]) if nums else (-1,)


def _bundle_version(app: Path) -> tuple[int, ...]:
    """A bundle's version from its Info.plist, else from its folder name."""
    try:
        with open(app / "Contents" / "Info.plist", "rb") as fh:
            info = plistlib.load(fh)
        version = str(info.get("CFBundleShortVersionString")
                      or info.get("CFBundleVersion") or "")
        if version:
            return _version_tuple(version)
    except (OSError, plistlib.InvalidFileException, ValueError):
        pass
    return _version_tuple(app.parent.name)


def mac_app_bundles() -> list[Path]:
    """Every KiCad.app found, newest version first, each listed once."""
    seen: dict[str, Path] = {}
    for pattern in MAC_APP_GLOBS:
        for hit in glob.glob(os.path.expanduser(pattern)):
            app = Path(hit)
            if (app / "Contents").is_dir():
                seen.setdefault(os.path.realpath(app), app)
    return sorted(seen.values(), key=_bundle_version, reverse=True)


def _windows_versions() -> list[Path]:
    """Windows version folders (``...\\KiCad\\10.0``), newest first, ranked
    across all roots at once so a per-user 10.0 beats a machine-wide 9.0."""
    found: list[Path] = []
    for root in WINDOWS_ROOTS:
        base = Path(root)
        if base.is_dir():
            found += [v for v in base.iterdir() if v.is_dir()]
    return sorted(found, key=lambda v: _version_tuple(v.name)
                  if re.fullmatch(r"[\d.]+", v.name) else (-1,), reverse=True)


def installed_kicad_clis() -> list[str]:
    """Every kicad-cli of an installed KiCad, newest first. PATH is not
    searched here; callers that want it look there first."""
    out: list[str] = []
    for version in _windows_versions():
        exe = version / "bin" / "kicad-cli.exe"
        if exe.is_file():
            out.append(str(exe))
    for app in mac_app_bundles():
        exe = app / "Contents" / "MacOS" / "kicad-cli"
        if exe.is_file():
            out.append(str(exe))
    out += [exe for exe in LINUX_CLIS if os.path.isfile(exe)]
    return out


def _app_of(cli: str) -> Optional[Path]:
    """The KiCad.app a macOS kicad-cli sits in, else None."""
    p = Path(cli)
    if p.parent.name == "MacOS" and p.parent.parent.name == "Contents" \
            and p.parent.parent.parent.suffix == ".app":
        return p.parent.parent.parent
    return None


def kicad_python(cli: str) -> str:
    """The Python that can ``import pcbnew`` for the KiCad that ``cli``
    belongs to.

    Windows ships ``python.exe`` beside ``kicad-cli.exe``. macOS ships a
    Python framework in the bundle. Linux builds pcbnew for the system
    Python, so it is the ``python3`` beside kicad-cli (``/usr/bin``) or
    on PATH. Falls back to the Windows name, which fails with a clear
    "not found" rather than running the wrong interpreter.
    """
    folder = os.path.dirname(cli)
    app = _app_of(cli)
    if app is not None:
        framework = app / "Contents" / "Frameworks" / "Python.framework" / "Versions"
        for version in ("Current", *sorted((p.name for p in framework.glob("3*")),
                                           key=_version_tuple, reverse=True)):
            exe = framework / version / "bin" / "python3"
            if exe.is_file():
                return str(exe)
        return str(framework / "Current" / "bin" / "python3")
    windows = os.path.join(folder, "python.exe")
    if os.path.isfile(windows) or cli.lower().endswith(".exe"):
        return windows
    for name in ("python3", "python"):
        beside = os.path.join(folder, name)
        if os.path.isfile(beside):
            return beside
    return shutil.which("python3") or windows


def bundled_ngspice_libraries() -> list[str]:
    """The ngspice shared library KiCad ships for its own simulator. It is
    a library, not a program eda-agent can run; reported so the user knows
    why a standalone ngspice is still needed."""
    out: list[str] = []
    for version in _windows_versions():
        out += sorted(glob.glob(str(version / "bin" / "ngspice.dll")))
    for app in mac_app_bundles():
        out += sorted(glob.glob(str(app / "Contents" / "PlugIns" / "sim" / "libngspice*.dylib")))
    return out


def extra_bin_dirs() -> tuple[str, ...]:
    """Folders searched after PATH: Homebrew and MacPorts on macOS."""
    return MAC_EXTRA_BIN


def which(name: str) -> Optional[str]:
    """``shutil.which``, then the folders a GUI-started macOS process lacks."""
    found = shutil.which(name)
    if found:
        return found
    for folder in extra_bin_dirs():
        exe = os.path.join(folder, name)
        if os.path.isfile(exe) and os.access(exe, os.X_OK):
            return exe
    return None
