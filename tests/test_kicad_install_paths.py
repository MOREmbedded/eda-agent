# SPDX-License-Identifier: Apache-2.0
"""KiCad is found where each platform's installer puts it.

The macOS cases build a fake ``KiCad.app`` in a temporary folder with
the layout the official disk image and ``brew install --cask kicad``
produce, so they run on any machine, CI's Windows runner included.
"""
from __future__ import annotations

import os
import plistlib
import stat
import sys
from pathlib import Path

import pytest

from eda_agent import kicad_install


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _bundle(apps: Path, folder: str, version: str) -> Path:
    """A KiCad.app as the disk image lays it out."""
    app = apps / folder / "KiCad.app" if folder else apps / "KiCad.app"
    contents = app / "Contents"
    _exe(contents / "MacOS" / "kicad-cli")
    _exe(contents / "Frameworks" / "Python.framework" / "Versions" / "3.9" / "bin" / "python3")
    (contents / "SharedSupport" / "symbols").mkdir(parents=True)
    (contents / "SharedSupport" / "footprints").mkdir(parents=True)
    (contents / "SharedSupport" / "3dmodels").mkdir(parents=True)
    sim = contents / "PlugIns" / "sim"
    sim.mkdir(parents=True)
    (sim / "libngspice.0.dylib").write_bytes(b"")
    with open(contents / "Info.plist", "wb") as fh:
        plistlib.dump({"CFBundleShortVersionString": version}, fh)
    return app


@pytest.fixture
def fake_mac(tmp_path, monkeypatch):
    """Two KiCad bundles, 9 in /Applications/KiCad and 10 beside it."""
    apps = tmp_path / "Applications"
    old = _bundle(apps, "KiCad", "9.0.6")
    new = _bundle(apps, "KiCad 10", "10.0.1")
    monkeypatch.setattr(kicad_install, "MAC_APP_GLOBS",
                        (str(apps / "KiCad.app"), str(apps / "KiCad*" / "KiCad.app")))
    monkeypatch.setattr(kicad_install, "WINDOWS_ROOTS", ())
    monkeypatch.setattr(kicad_install, "LINUX_CLIS", ())
    return old, new


def test_newest_bundle_first_by_its_info_plist(fake_mac):
    old, new = fake_mac
    # "KiCad 10" sorts below "KiCad" as text; the plist decides.
    assert kicad_install.mac_app_bundles() == [new, old]
    assert kicad_install.installed_kicad_clis()[0] == str(new / "Contents" / "MacOS" / "kicad-cli")


def test_bundle_version_falls_back_to_folder_name(tmp_path):
    app = tmp_path / "KiCad 8.0" / "KiCad.app"
    (app / "Contents").mkdir(parents=True)
    assert kicad_install._bundle_version(app) == (8, 0)


def test_mac_kicad_python_is_the_bundled_framework(fake_mac):
    _, new = fake_mac
    framework = new / "Contents" / "Frameworks" / "Python.framework" / "Versions"
    cli = str(new / "Contents" / "MacOS" / "kicad-cli")
    # Without a "Current" link the newest versioned folder is used.
    assert kicad_install.kicad_python(cli) == str(framework / "3.9" / "bin" / "python3")
    _exe(framework / "Current" / "bin" / "python3")
    assert kicad_install.kicad_python(cli) == str(framework / "Current" / "bin" / "python3")


def test_windows_kicad_python_is_beside_the_cli(tmp_path):
    cli = _exe(tmp_path / "KiCad" / "9.0" / "bin" / "kicad-cli.exe")
    assert kicad_install.kicad_python(str(cli)) == str(cli.parent / "python.exe")


def test_linux_kicad_python_is_the_system_python3(tmp_path):
    cli = _exe(tmp_path / "usr" / "bin" / "kicad-cli")
    py = _exe(tmp_path / "usr" / "bin" / "python3")
    assert kicad_install.kicad_python(str(cli)) == str(py)


def test_find_kicad_cli_falls_back_to_the_app_bundle(fake_mac, monkeypatch):
    import shutil

    from eda_agent.convert.altium_kicad import pipeline
    _, new = fake_mac
    monkeypatch.delenv("EDA_AGENT_KICAD_CLI", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    cli = pipeline.find_kicad_cli()
    assert cli == str(new / "Contents" / "MacOS" / "kicad-cli")
    assert pipeline.kicad_cli_refusal(cli) == ""
    assert pipeline._kicad_python(cli).endswith(os.path.join("bin", "python3"))


def test_library_provider_reads_the_bundle_shared_support(fake_mac, monkeypatch):
    from eda_agent.libimport.providers import kicad_local
    _, new = fake_mac
    for var in ("EDA_AGENT_KICAD_SYMBOL_DIR", "KICAD_SYMBOL_DIR",
                "EDA_AGENT_KICAD_FOOTPRINT_DIR", "KICAD_FOOTPRINT_DIR",
                "EDA_AGENT_KICAD_3DMODEL_DIR", "KICAD_3DMODEL_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(kicad_local, "_WINDOWS_ROOTS", ())
    monkeypatch.setattr(kicad_local, "_POSIX_ROOTS", ())
    support = new / "Contents" / "SharedSupport"
    assert kicad_local._symbol_dir() == support / "symbols"
    assert kicad_local._footprint_dir() == support / "footprints"
    assert kicad_local._model_dir() == support / "3dmodels"


def test_bundled_ngspice_is_reported_from_the_bundle(fake_mac):
    _, new = fake_mac
    libs = kicad_install.bundled_ngspice_libraries()
    assert str(new / "Contents" / "PlugIns" / "sim" / "libngspice.0.dylib") in libs


def test_homebrew_programs_are_found_without_them_on_path(tmp_path, monkeypatch):
    import shutil
    brew_bin = tmp_path / "opt" / "homebrew" / "bin"
    ng = _exe(brew_bin / "ngspice")
    monkeypatch.setattr(kicad_install, "MAC_EXTRA_BIN", (str(brew_bin),))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert kicad_install.which("ngspice") == str(ng)
    assert kicad_install.which("not-there") is None


def test_ngspice_lookup_uses_homebrew(tmp_path, monkeypatch):
    import shutil

    from eda_agent.sim import ngspice
    brew_bin = tmp_path / "brew"
    ng = _exe(brew_bin / "ngspice")
    monkeypatch.delenv("EDA_AGENT_NGSPICE", raising=False)
    monkeypatch.setattr(kicad_install, "MAC_EXTRA_BIN", (str(brew_bin),))
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert ngspice.find_ngspice() == str(ng)


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_api_socket_is_in_tmp_on_macos_and_linux(platform, tmp_path, monkeypatch):
    from eda_agent.bridge import kicad_ipc
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    # $TMPDIR on macOS is a per-user /var/folders path KiCad never uses.
    monkeypatch.setenv("TMPDIR", str(tmp_path / "var-folders"))
    monkeypatch.setattr(sys, "platform", platform)
    assert kicad_ipc.default_socket_path() == "/tmp/kicad/api.sock"


def test_api_socket_of_the_flathub_kicad(tmp_path, monkeypatch):
    from eda_agent.bridge import kicad_ipc
    sock = tmp_path / ".var" / "app" / "org.kicad.KiCad" / "cache" / "tmp" / "kicad" / "api.sock"
    sock.parent.mkdir(parents=True)
    sock.write_bytes(b"")
    monkeypatch.delenv("KICAD_API_SOCKET", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    assert kicad_ipc.default_socket_path() == str(sock)


def test_api_socket_variable_wins(monkeypatch):
    from eda_agent.bridge import kicad_ipc
    monkeypatch.setenv("KICAD_API_SOCKET", "ipc:///private/tmp/kicad/api.sock")
    assert kicad_ipc.default_socket_path() == "/private/tmp/kicad/api.sock"
