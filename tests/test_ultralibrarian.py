# SPDX-License-Identifier: Apache-2.0
"""Ultra Librarian pick-up: opening the search, finding the person's
download, checking it and filing it into the workspace. No network."""

from __future__ import annotations

import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from eda_agent.partdocs import ultralibrarian as ul

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nEND-ISO-10303-21;\n"


def _zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, body in members.items():
            zf.writestr(name, body)
    return path


def _ul_zip(folder: Path, name: str = "ul_LM5085MM_NOPB.zip") -> Path:
    return _zip(folder / name, {
        "LM5085MM_NOPB/AltiumDesigner/LM5085MM_NOPB.SchLib": b"schlib",
        "LM5085MM_NOPB/AltiumDesigner/LM5085MM_NOPB.PcbLib": b"pcblib",
        "LM5085MM_NOPB/AltiumDesigner/LM5085MM_NOPB.LibPkg": b"libpkg",
        "LM5085MM_NOPB/STEP/DGK0008A.step": STEP,
        "LM5085MM_NOPB/KiCADv6/LM5085.kicad_sym": b"(kicad_symbol_lib)",
        "LM5085MM_NOPB/readme.txt": b"read me",
    })


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "ws" / ".eda").mkdir(parents=True)
    return tmp_path / "ws"


def test_search_url_quotes_the_part_number():
    assert ul.search_url("LM5085") == \
        "https://app.ultralibrarian.com/search?queryText=LM5085"
    assert ul.search_url("LTC3780EGN#PBF").endswith("queryText=LTC3780EGN%23PBF")
    with pytest.raises(ValueError):
        ul.search_url("  ")


def test_open_search_only_hands_the_url_to_the_browser():
    seen = []
    out = ul.open_search("LM5085", opener=lambda url: seen.append(url) or True)
    assert out["ok"] and seen == [out["url"]]


def test_open_search_reports_a_missing_browser():
    out = ul.open_search("LM5085", opener=lambda url: False)
    assert not out["ok"] and "by hand" in out["reason"]


def test_downloads_dir_honours_the_override(monkeypatch, tmp_path):
    monkeypatch.setenv("EDA_AGENT_DOWNLOADS_DIR", str(tmp_path))
    assert ul.downloads_dir() == tmp_path


@pytest.mark.parametrize("name, kind", [
    ("a/b.STEP", "step"), ("x.stp", "step"), ("x.SchLib", "schlib"),
    ("x.PcbLib", "pcblib"), ("x.LibPkg", "libpkg"), ("x.IntLib", "intlib"),
    ("x.kicad_mod", "kicad"), ("x.pdf", "doc"), ("x.bxl", "other"),
])
def test_members_are_classified_by_extension(name, kind):
    assert ul.classify_member(name) == kind


def test_inspect_matches_the_part_number_loosely(tmp_path):
    z = _ul_zip(tmp_path)
    info = ul.inspect_zip(z, "LM5085MM/NOPB")
    assert info["ok"] and info["mpn_match"] and info["ultra_librarian_name"]
    assert {"step", "schlib", "pcblib", "libpkg", "kicad"} <= set(info["kinds"])
    assert not ul.inspect_zip(z, "TPS54331")["mpn_match"]


def test_inspect_refuses_a_non_zip_and_an_empty_one(tmp_path):
    bad = tmp_path / "x.zip"
    bad.write_bytes(b"<html>sign in</html>")
    assert not ul.inspect_zip(bad, "X")["ok"]
    empty = _zip(tmp_path / "LM5085.zip", {"readme.txt": b"hi"})
    assert not ul.inspect_zip(empty, "LM5085")["ok"]


def test_find_downloads_skips_other_parts_old_and_partial_files(tmp_path):
    dl = tmp_path / "dl"
    _zip(dl / "ul_TPS54331.zip", {"TPS54331/x.step": STEP})
    old = _ul_zip(dl, "old_LM5085.zip")
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    (dl / "ul_LM5085.zip.crdownload").write_bytes(b"PK")
    new = _ul_zip(dl)
    hits = ul.find_downloads("LM5085", dl, since=time.time() - 60)
    assert [h["path"] for h in hits] == [str(new)]


def test_pick_up_files_the_altium_and_step_members(ws, tmp_path):
    dl = tmp_path / "dl"
    src = _ul_zip(dl)
    out = ul.pick_up("LM5085MM/NOPB", ws, downloads=dl)
    assert out["ok"], out
    dest = ws / ".eda" / "models" / "LM5085MM_NOPB" / "ultralibrarian"
    assert Path(out["folder"]) == dest
    kinds = sorted(f["kind"] for f in out["files"])
    assert kinds == ["doc", "libpkg", "pcblib", "schlib", "step"]
    assert out["step"] and Path(out["step"][0]).read_bytes() == STEP
    assert not src.exists(), "the ZIP is moved out of Downloads"
    assert Path(out["zip"]).is_file() and Path(out["zip"]).parent == dest / "download"
    assert any("kicad" in s["why"] for s in out["skipped"])
    manifest = json.loads((dest / "ultralibrarian.json").read_text())
    assert manifest["zip_sha256"] == out["zip_sha256"]


def test_pick_up_can_copy_instead_of_move(ws, tmp_path):
    src = _ul_zip(tmp_path / "dl")
    out = ul.pick_up("LM5085", ws, zip_path=src, move=False)
    assert out["ok"] and src.exists()


def test_pick_up_says_what_to_do_when_nothing_was_downloaded(ws, tmp_path):
    (tmp_path / "dl").mkdir()
    out = ul.pick_up("LM5085", ws, downloads=tmp_path / "dl")
    assert not out["ok"]
    assert out["search_url"].endswith("LM5085")
    assert "terms" in out["note"]


def test_pick_up_waits_for_the_download(ws, tmp_path, monkeypatch):
    dl = tmp_path / "dl"
    dl.mkdir()
    calls = {"n": 0}
    real = ul.find_downloads

    def late(mpn, folder, since):
        calls["n"] += 1
        if calls["n"] == 2:
            _ul_zip(dl)
        return real(mpn, folder, since)

    monkeypatch.setattr(ul, "find_downloads", late)
    monkeypatch.setattr(ul.time, "sleep", lambda s: None)
    out = ul.pick_up("LM5085", ws, downloads=dl, wait_s=30, poll_s=0.2)
    assert out["ok"] and calls["n"] == 2


def test_unsafe_paths_and_fake_step_files_are_refused(ws, tmp_path):
    src = _zip(tmp_path / "dl" / "ul_LM5085.zip", {
        "../../evil.step": STEP,
        "C:/Windows/evil.SchLib": b"x",
        "LM5085/STEP/fake.step": b"<html>not a model</html>",
        "LM5085/STEP/real.step": STEP,
    })
    out = ul.pick_up("LM5085", ws, zip_path=src)
    dest = Path(out["folder"])
    assert [Path(p).name for p in out["step"]] == ["real.step"]
    for f in out["files"]:
        assert Path(f["path"]).resolve().is_relative_to(dest.resolve())
    whys = {s["name"]: s["why"] for s in out["skipped"]}
    assert whys["../../evil.step"] == "unsafe path"
    assert whys["C:/Windows/evil.SchLib"] == "unsafe path"
    assert "STEP" in whys["LM5085/STEP/fake.step"]
    assert not (tmp_path / "evil.step").exists()


def test_part_fetch_docs_points_at_the_pickup_for_ultra_librarian():
    import inspect

    from eda_agent.partdocs import fetch

    assert "part_ul_open" in inspect.getsource(fetch)
