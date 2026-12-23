# SPDX-License-Identifier: Apache-2.0
"""Exports from saved files by altium_monkey, a separate AGPL program.

A stand-in with the same command line answers here. Tested is what
eda-agent hands it: a complete copy of the design and never the design,
only commands that export, and a reply that says what was read."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from eda_agent import altium_monkey as am

FAKE = Path(__file__).parent / "fake_altium_cruncher" / "acr.py"


@pytest.fixture(autouse=True)
def _own_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_AGENT_SIM_JOBS", str(tmp_path / "jobs"))
    monkeypatch.setenv("EDA_AGENT_FEATURES_FILE", str(tmp_path / "features.json"))
    monkeypatch.delenv("FAKE_ACR", raising=False)


@pytest.fixture
def acr(tmp_path, monkeypatch):
    folder = tmp_path / "tools"
    folder.mkdir()
    if sys.platform == "win32":
        p = folder / "acr.cmd"
        p.write_text(f'@"{sys.executable}" "{FAKE}" %*\r\n', encoding="utf-8")
    else:
        p = folder / "acr"
        p.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n', encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv(am.ENV, str(p))
    return p


@pytest.fixture
def project(tmp_path):
    """A project with a sheet in a subfolder, one in a shared folder beside
    it, a board, a sheet that is gone, and files that are not its own."""
    top = tmp_path / "design"
    for rel in ("amp/Amp.PcbDoc", "amp/sheets/Power.SchDoc", "shared/Clock.SchDoc",
                "amp/Amp.Annotation", "amp/Notes.docx", "amp/Old.SchDoc"):
        p = top / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(rel)
    prj = top / "amp" / "Amp.PrjPcb"
    prj.write_bytes("\r\n".join([
        "[Design]", "Version=1.0", "[Document1]", "DocumentPath=sheets\\Power.SchDoc",
        "[Document2]", "DocumentPath=..\\shared\\Clock.SchDoc", "[Document3]",
        "DocumentPath=Amp.PcbDoc", "[Document4]", "DocumentPath=sheets\\Gone.SchDoc",
        "[Document5]", "DocumentPath=Notes.docx", ""]).encode("utf-8"))
    return prj


def _snapshot(top: Path) -> dict:
    return {str(p): p.read_bytes() for p in top.rglob("*") if p.is_file()}


def _done(started):
    return am.wait(started["folder"], 30)


def _answer(res) -> dict:
    assert res["state"] == "done", res
    return json.loads((Path(res["output"]) / res["files"][0]["file"]).read_text())


def test_a_project_is_read_from_a_complete_copy_with_its_folders_kept(acr, project):
    before = _snapshot(project.parents[1])
    res = _done(am.start("review", str(project)))
    got = _answer(res)
    assert got["read"] == ["amp/Amp.Annotation", "amp/Amp.PcbDoc", "amp/Amp.PrjPcb",
                           "amp/sheets/Power.SchDoc", "shared/Clock.SchDoc"]
    assert res["left_out"] == ["sheets\\Gone.SchDoc"] and res["files_read"] == 5
    assert res["file_count"] == 1
    assert _snapshot(project.parents[1]) == before
    assert str(project) not in got["argv"][1]
    assert not (Path(res["folder"]) / "run" / "source").exists()


def test_saved_names_the_newest_file_that_was_read(acr, project):
    old, new = time.time() - 9000, time.time() - 600
    for p in project.parents[1].rglob("*"):
        if p.is_file():
            os.utime(p, (old, old))
    os.utime(project.parent / "sheets" / "Power.SchDoc", (new, new))
    os.utime(project.parent / "Old.SchDoc")
    res = _done(am.start("bom", str(project)))
    assert res["saved"] == time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(new))


@pytest.mark.parametrize("job", sorted(am.JOBS))
def test_every_export_runs_its_own_command(acr, project, tmp_path, job):
    spec = am.JOBS[job]
    res = _done(am.start(job, str(project), variant="Rev A" if spec.variant else "",
                         fmt=spec.formats[-1] if spec.formats else ""))
    argv = _answer(res)["argv"]
    assert argv[0] == spec.command
    assert ("--variant" in argv) == spec.variant
    if spec.variant:
        assert argv[argv.index("--variant") + 1] == "Rev A"
    if spec.formats:
        assert argv[argv.index("--format") + 1] == spec.formats[-1]
    if job in ("board-svg", "board-picture", "gerber", "ipc2581"):
        assert "--no-cache" in argv


def test_no_export_can_write_altium_files_or_drive_altium():
    """acr has commands that do both; none of them is an export here."""
    allowed = {"design", "bom", "pnp", "compile", "notes", "sch-svg", "pcb-svg", "toon",
               "gerbz", "ipc2581", "json-dump"}
    assert {j.command for j in am.JOBS.values()} == allowed


@pytest.mark.parametrize("args, says", [
    (dict(job="vdoc"), "no export 'vdoc'"),
    (dict(job="clean"), "no export 'clean'"),
    (dict(job="pick-place", source="board"), "reads .prjpcb, not Amp.PcbDoc"),
    (dict(job="bom", fmt="pdf"), "has the formats csv"),
    (dict(job="gerber", fmt="csv"), "leave format empty"),
    (dict(job="notes", variant="A"), "no assembly variant"),
    (dict(job="bom", variant="--config=x"), "not a variant name"),
    (dict(job="bom", source="Amp.PrjPcb"), "full path of a saved file"),
    (dict(job="bom", out_dir="here"), "full path, not 'here'"),
])
def test_what_cannot_be_exported_is_said_before_anything_is_copied(acr, project, tmp_path,
                                                                   args, says):
    if args.get("source") == "board":
        args = {**args, "source": str(project.with_suffix(".PcbDoc"))}
    with pytest.raises(am.MonkeyError, match=".*") as e:
        am.start(**{"source": str(project), **args})
    assert says in str(e.value)
    assert not (tmp_path / "jobs").exists()


def test_a_folder_with_files_in_it_is_never_written_to(acr, project):
    with pytest.raises(am.MonkeyError, match="already holds files"):
        am.start("bom", str(project), out_dir=str(project.parent))


@pytest.mark.parametrize("mode, says", [("fail", "unknown record 77"),
                                        ("empty", "without writing a file")])
def test_a_failed_export_says_why(acr, project, monkeypatch, mode, says):
    monkeypatch.setenv("FAKE_ACR", mode)
    res = _done(am.start("gerber", str(project)))
    assert res["state"] == "failed" and says in res["error"]


def test_a_long_export_is_followed_by_its_folder(acr, project, monkeypatch):
    monkeypatch.setenv("FAKE_ACR", "slow")
    res = am.start("json", str(project))
    assert res["state"] == "running" and "files" not in res
    assert _done(res)["state"] == "done"


def _call(name, **kw):
    from eda_agent.tools.offline_export import register_offline_export_tools
    tools = {}

    class Mcp:
        def tool(self):
            return lambda fn: tools.setdefault(fn.__name__, fn)
    register_offline_export_tools(Mcp())
    return asyncio.run(tools[name](**kw))


def test_the_tool_answers_with_files_and_what_it_read(acr, project):
    res = _call("proj_export_offline", what="Review", source=str(project))
    assert res["ok"] and res["state"] == "done" and "last saved" in res["note"]
    again = _call("proj_export_offline_status", folder=res["folder"])
    assert again["files"] == res["files"]
    assert not _call("proj_export_offline_status", folder=str(project.parent))["ok"]


def test_the_tool_says_how_to_get_the_program(project, tmp_path, monkeypatch):
    monkeypatch.setenv(am.ENV, str(tmp_path / "nowhere"))
    res = _call("proj_export_offline", what="bom", source=str(project))
    assert not res["ok"] and res["feature"] == "altium-monkey" and am.ENV in res["error"]


def test_switched_off_it_does_not_run(acr, project):
    from eda_agent.features import state
    state.set_switch("altium-monkey", False)
    res = _call("proj_export_offline", what="bom", source=str(project))
    assert not res["ok"] and "switched off" in res["error"]


def test_the_program_is_found_by_folder_and_asked_its_version(acr, monkeypatch):
    if sys.platform != "win32":
        monkeypatch.setenv(am.ENV, str(acr.parent))
    assert am.find()["path"] == str(acr) and am.version() == "1.2.3"
