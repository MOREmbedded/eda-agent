# SPDX-License-Identifier: Apache-2.0
"""An item opened from an Altium 365 server is never saved locally.

Its edit copy lies in Altium's VaultEditCache. A plain save writes that copy
and clears the modified flag, so Altium later closes the tab without its Save
to Server prompt and deletes the copy, edits and all. Every save the bridge
makes in place asks ServerItemHeld first, and the reply names what was left.

The routines are compiled with Free Pascal as they are in the scripts.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.pascal_source import functions, strip_comments
from tests.test_force_recompile_saves_one_project import _STANDINS, _whole
from tests.test_read_only_files_are_not_saved import _PATHS_JSON

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "altium"

_DRIVER = r"""
var
  Dir : String;

{ Listed is the path the project reports, which can be a bare file name. }
procedure Visit(Folder, Name : String; Bare, IsModified, ByTool : Boolean);
var S : TServerDoc; R : TDocRef; Before : LongInt;
begin
  S := TServerDoc.Create; S.Path := Dir + Folder + Name; S.Modified := IsModified;
  R := TDocRef.Create; R.FPath := S.Path;
  if Bare then R.FPath := Name;
  if ByTool then Edited.Add(UpperCase(R.FPath));
  Client.Open.AddObject(UpperCase(R.FPath), S);
  Before := SaveAttempts;
  SaveOneDocByDocRef(R);
  WriteLn(Name, '|', SaveAttempts - Before, '|', S.Modified);
end;

begin
  Dir := ParamStr(1);
  Client := TClient.Create; Client.Open := TStringList.Create;
  Edited := TStringList.Create;
  WriteLn(ServerItemNote('{"success":true,"data":{"a":1}}'));
  Visit('', 'Local.SchLib', False, True, True);
  Visit('VaultEditCache\A\', 'Tool.SchLib', False, True, True);
  Visit('VaultEditCache\B\', 'Bare.PcbLib', True, True, True);
  Visit('VaultEditCache\C\', 'Clean.SchDot', False, False, False);
  SaveScope := 'edited'; SavePassSeen := '';
  Visit('VaultEditCache\D\', 'Stop.SchLib', False, True, True);
  WriteLn(WritesFailed, ' ', ServerItemFiles);
  WriteLn(ServerItemNote('{"success":true,"data":{"a":1}}'));
  WriteLn(ServerItemNote('{"success":false}'));
end.
"""


def test_the_save_pass_leaves_server_items_modified(tmp_path):
    fpc = shutil.which("fpc")
    if not fpc:
        pytest.skip("Free Pascal Compiler (fpc) is not installed or not on PATH")
    docs = tmp_path / "docs"
    docs.mkdir()
    routines = [_whole("Main.pas", n).replace("MkSet(rfReplaceAll)", "[rfReplaceAll]")
                for n in ("NoteWriteFailed", "SaveHeldBack", "ReadOnlyHeld",
                          "IsServerItemPath", "ServerItemHeld", "SaveOneDocByDocRef")]
    src = tmp_path / "si.pas"
    src.write_text("\n".join([
        "program si;", "{$mode delphi}{$H+}", "uses SysUtils, Classes;", _STANDINS,
        *routines, _PATHS_JSON, _whole("StatusForm.pas", "ServerItemNote"), _DRIVER]),
        encoding="utf-8")
    built = subprocess.run([fpc, "-v0", f"-FE{tmp_path}", str(src)],
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    exe = next(p for p in (tmp_path / "si.exe", tmp_path / "si") if p.exists())
    ran = subprocess.run([str(exe), str(docs) + "\\"], capture_output=True,
                         text=True, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    out = ran.stdout.splitlines()
    assert out[0] == '{"success":true,"data":{"a":1}}'
    assert out[1:6] == ["Local.SchLib|1|FALSE",      # an ordinary library is saved
                        "Tool.SchLib|0|TRUE",        # the flag is kept
                        "Bare.PcbLib|0|TRUE",
                        "Clean.SchDot|0|FALSE",
                        "Stop.SchLib|0|TRUE"]
    assert out[6] == "0 Tool.SchLib|Bare.PcbLib|Stop.SchLib"
    data = json.loads(out[7])["data"]
    assert data["server_items_not_saved"] == ["Tool.SchLib", "Bare.PcbLib", "Stop.SchLib"]
    assert out[8] == '{"success":false}'


def _code(unit: str) -> dict[str, str]:
    return functions(strip_comments((_SCRIPTS / unit).read_text(
        encoding="utf-8", errors="replace")))


@pytest.mark.parametrize("unit,name", [
    ("Main.pas", "SaveOneDocByDocRef"), ("Application.pas", "App_SaveDocument"),
    ("Application.pas", "App_ReloadDocument"), ("Library.pas", "RefreshSchLibFromDisk"),
])
def test_a_save_in_place_asks_first(unit, name):
    body = _code(unit)[name]
    asked = body.index("ServerItemHeld(")
    assert asked < body.index("DoFileSave(")
    if "SetModified(True)" in body:
        assert asked < body.index("SetModified(True)")


def test_a_named_save_is_skipped_for_a_server_item():
    body = _code("Application.pas")["App_SaveDocument"]
    assert "If (Not Locked) And (Not OnServer) Then" in body


def test_save_all_does_not_claim_saved_over_a_server_item():
    body = _code("Application.pas")["App_SaveAll"]
    assert "(SaveAttempts = 0) And (ServerItemFiles <> '')" in body
    assert "(ReadOnlyUnsaved = 0) And (ServerItemFiles = '')" in body


def test_a_saving_close_stops_before_closing_over_a_server_item():
    body = _code("Project.pas")["Proj_Close"]
    assert (body.index("SaveProjectFile(Project)") < body.index("If ServerItemFiles <> ''")
            < body.index("WorkspaceManager:CloseObject"))


def test_altiums_own_save_commands_are_refused_while_one_is_edited():
    form = _code("StatusForm.pas")
    body = form["ServerItemRefusal"]
    for command in ("project.save_all", "application.execute_menu",
                    "application.run_process", "generic.run_process"):
        assert f"'{command}'" in body
    assert "EditedServerItems(0)" in body
    one = form["ProcessOne"]
    assert one.index("ServerItemRefusal(") < one.index("HandleApplicationCommand(")
    assert "ServerItemNote(Result)" in one
    assert "ServerItemFiles := '';" in form["ResetItemState"]


def test_only_stop_server_saves_when_the_bridge_ends():
    """The idle stop, Detach button and stop file end in FinalisePump."""
    body = _code("StatusForm.pas")["FinalisePump"]
    assert "Save" not in body
