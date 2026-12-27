# SPDX-License-Identifier: Apache-2.0
"""Copies of unsaved library edits: the store, never Altium."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from eda_agent import edit_backup as eb

GUID = "Altium Designer {C467EF53-5F34-4D50-A8DE-15DB26DFE1A9}"
INFO = ("H  VaultGUID=1909F8AA|VaultHRID=Some A365|ItemGUID=141EEF15|"
        "RevisionHRID=SYM-000111-2|RevisionGUID=24E5563D|DisplayName=SX127x|"
        "Modified=False|LocalEditsOnly=False ")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A fake PROGRAMDATA / APPDATA with one edit-cache item and a home."""
    pd, ad, home = tmp_path / "pd", tmp_path / "ad", tmp_path / "home"
    item = pd / "Altium" / GUID / "VaultEditCache" / "F67F5E1DF7DEE0A5" / "Released"
    item.mkdir(parents=True)
    (item / "Revision.Info").write_bytes(b"\x02\x00" + INFO.encode())
    (item / "SYM-000111-2.SchLib").write_bytes(b"original")
    (ad / "Altium" / GUID).mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("PROGRAMDATA", str(pd))
    monkeypatch.setenv("APPDATA", str(ad))
    monkeypatch.delenv(eb.ENV_DIR, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return {"item": item, "appdata": ad / "Altium" / GUID, "root": tmp_path / "F" / "backups",
            "settings": {**eb.DEFAULTS, "dir": str(tmp_path / "F" / "backups")}}


def test_revision_info_fields(machine):
    info = eb.parse_revision_info(machine["item"] / "Revision.Info")
    assert info["RevisionHRID"] == "SYM-000111-2"
    assert info["DisplayName"] == "SX127x"
    assert info["Modified"] == "False"


def test_first_pass_copies_cache_with_item_name(machine):
    result = eb.run_once(machine["settings"])
    assert not result["errors"]
    names = sorted(Path(c["backup"]).name.split("__", 1)[1] for c in result["copied"])
    assert names == ["Revision.Info", "SYM-000111-2.SchLib"]
    rows = eb.list_backups(machine["root"], "sx127")
    lib = [r for r in rows if r["backup"].endswith(".SchLib")][0]
    assert lib["RevisionHRID"] == "SYM-000111-2" and lib["kind"] == "edit-cache"
    assert Path(lib["backup"]).read_bytes() == b"original"


def test_unchanged_file_is_not_copied_again(machine):
    eb.run_once(machine["settings"])
    again = eb.run_once(machine["settings"])
    assert again["copied"] == [] and again["unchanged"] == 2
    # Touched but same bytes: still one copy.
    lib = machine["item"] / "SYM-000111-2.SchLib"
    os.utime(lib, (1, 1))
    assert eb.run_once(machine["settings"])["copied"] == []


def test_changed_file_gets_a_new_copy_and_old_one_stays(machine):
    eb.run_once(machine["settings"], now=datetime(2026, 12, 24, 1, tzinfo=timezone.utc))
    (machine["item"] / "SYM-000111-2.SchLib").write_bytes(b"edited")
    result = eb.run_once(machine["settings"],
                         now=datetime(2026, 12, 24, 2, tzinfo=timezone.utc))
    assert [Path(c["backup"]).name.split("__")[1] for c in result["copied"]] == [
        "SYM-000111-2.SchLib"]
    libs = [r for r in eb.list_backups(machine["root"]) if r["backup"].endswith(".SchLib")]
    assert [Path(r["backup"]).read_bytes() for r in libs] == [b"original", b"edited"]


def test_altium_autosave_versions_share_one_history(machine):
    rec = machine["appdata"] / "Recovery"
    rec.mkdir()
    (rec / "SYM-000111-2.~(1).SchLib").write_bytes(b"autosave 1")
    eb.run_once(machine["settings"], now=datetime(2026, 12, 24, 1, tzinfo=timezone.utc))
    # Altium renumbers: old ~(1) becomes ~(2), a new ~(1) is written.
    (rec / "SYM-000111-2.~(1).SchLib").rename(rec / "SYM-000111-2.~(2).SchLib")
    (rec / "SYM-000111-2.~(1).SchLib").write_bytes(b"autosave 2")
    eb.run_once(machine["settings"], now=datetime(2026, 12, 24, 2, tzinfo=timezone.utc))
    rows = eb.list_backups(machine["root"])
    auto = [r for r in rows if r["kind"] == "autosave"]
    assert {r["key"] for r in auto} == {"SYM-000111-2.SchLib"}
    assert sorted(Path(r["backup"]).read_bytes() for r in auto) == [
        b"autosave 1", b"autosave 1", b"autosave 2"]


def test_autosave_folder_inside_backup_root_is_watched(machine):
    own = machine["root"] / eb.AUTOSAVE_SUBDIR
    own.mkdir(parents=True)
    (own / "PCC-000882-1.~(1).PcbLib").write_bytes(b"pcb")
    result = eb.run_once(machine["settings"])
    assert any(c["kind"] == "autosave" for c in result["copied"])
    assert str(own) in [s["path"] for s in result["sources"]]


def test_nothing_is_written_into_altium_folders(machine):
    before = {p: p.read_bytes() for p in machine["item"].rglob("*") if p.is_file()}
    eb.run_once(machine["settings"])
    after = {p: p.read_bytes() for p in machine["item"].rglob("*") if p.is_file()}
    assert before == after
    assert not list((machine["appdata"]).rglob("*.json"))


def test_prune_keeps_newest_and_recent(machine):
    lib = machine["item"] / "SYM-000111-2.SchLib"
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    for n in range(5):
        lib.write_bytes(f"v{n}".encode())
        eb.run_once({**machine["settings"], "keep": 100}, now=start + timedelta(days=n))
    folder = next((machine["root"] / "edit-cache").iterdir())
    assert len(list(folder.glob("*SchLib" + eb.META))) == 5
    removed = eb.prune(machine["root"], keep=2, keep_days=30,
                       now=start + timedelta(days=60))
    left = sorted(p.read_bytes() for p in folder.glob("*.SchLib"))
    assert removed >= 3 and left == [b"v3", b"v4"]
    # Within keep_days nothing goes, however many there are.
    assert eb.prune(machine["root"], keep=1, keep_days=365,
                    now=start + timedelta(days=60)) == 0


def test_restore_copies_out_and_refuses_bad_input(machine, tmp_path):
    eb.run_once(machine["settings"])
    lib = [r for r in eb.list_backups(machine["root"]) if r["backup"].endswith(".SchLib")][0]
    out = eb.restore(lib["backup"], machine["root"], tmp_path / "out")
    assert Path(out["restored_to"]).name == "SYM-000111-2.SchLib"
    assert Path(out["restored_to"]).read_bytes() == b"original"
    assert out["item"] == "SYM-000111-2"
    with pytest.raises(ValueError):                     # exists already
        eb.restore(lib["backup"], machine["root"], tmp_path / "out")
    with pytest.raises(ValueError):                     # not a backup here
        eb.restore(machine["item"] / "SYM-000111-2.SchLib", machine["root"])
    with pytest.raises(ValueError):                     # into the edit cache
        eb.restore(lib["backup"], machine["root"], machine["item"])
    Path(lib["backup"]).write_bytes(b"tampered")
    with pytest.raises(ValueError):
        eb.restore(lib["backup"], machine["root"], tmp_path / "out2")


def test_settings_roundtrip_and_env_override(machine, monkeypatch, tmp_path):
    s = eb.write_settings({"enabled": True, "dir": "F:/x", "interval_minutes": 3})
    assert s["enabled"] is True and s["interval_minutes"] == 3.0
    assert eb.backup_root(s) == Path("F:/x")
    monkeypatch.setenv(eb.ENV_DIR, str(tmp_path / "env"))
    assert eb.backup_root(s) == tmp_path / "env"
    assert eb.write_settings({"dir": None})["dir"] == ""
    with pytest.raises(ValueError):
        eb.write_settings({"nope": 1})
    assert eb.read_settings(tmp_path / "missing.json") == {
        **eb.DEFAULTS, "interval_minutes": 2.0}


def test_watcher_off_by_default_and_one_owner(machine):
    assert eb.start_background(machine["root"]) is None
    root = machine["root"]
    root.mkdir(parents=True)
    assert eb._claim(root, 60, "a") is True
    assert eb._claim(root, 60, "b") is False            # a is fresh
    lock = json.loads((root / "watcher.json").read_text())
    lock["heartbeat"] -= 60 * eb.STALE_INTERVALS + 1
    (root / "watcher.json").write_text(json.dumps(lock))
    assert eb._claim(root, 60, "b") is True             # a went stale


def test_watch_runs_passes(machine):
    made = eb.watch(settings={**machine["settings"], "interval_minutes": 0.25},
                    root=machine["root"], passes=1)
    assert made == 1
    assert eb.status(machine["settings"], machine["root"])["last_run_utc"]


def test_background_watcher_stops_when_switched_off(machine):
    eb.write_settings({"enabled": False, "dir": str(machine["root"])})
    assert eb.watch(root=machine["root"], follow_enabled=True, passes=5) == 0


def test_status_hints_at_autosave_when_none(machine):
    st = eb.status(machine["settings"], machine["root"])
    assert "Auto Save" in st["autosave_hint"]
    assert st["edit_caches"]


def test_cli_edit_backup(machine, capsys):
    from eda_agent import cli
    assert cli.cmd_edit_backup("config", directory=str(machine["root"]), enabled=True) == 0
    assert eb.read_settings()["enabled"] is True
    assert cli.cmd_edit_backup("run") == 0
    assert "2 copied" in capsys.readouterr().out
    assert cli.cmd_edit_backup("list", "SYM-000111") == 0
    assert "SYM-000111-2" in capsys.readouterr().out
    assert cli.cmd_edit_backup("restore") == 2
    assert cli.cmd_edit_backup("status", as_json=True) == 0
    assert json.loads(capsys.readouterr().out)["root"] == str(machine["root"])
