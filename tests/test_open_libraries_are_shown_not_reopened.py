# SPDX-License-Identifier: Apache-2.0
"""A library that is open is shown, never opened a second time.

WorkspaceManager:OpenObject takes about 2 s for a library that is already
open, and a read ran it twice (there and back). Client.ShowDocument, which
app_set_active_document uses, takes about 0.3 s.
"""
from __future__ import annotations

import re
from pathlib import Path

from eda_agent.tools.application import _LIST_ALL_UP_TO, _loaded_first
from tests.pascal_source import load

_ALT = Path(__file__).resolve().parents[1] / "scripts" / "altium"
_LIB = load(_ALT / "Library.pas")
_UTILS = load(_ALT / "Utils.pas")
_OPEN = "RunProcess('WorkspaceManager:OpenObject')"


def test_every_library_open_tries_to_show_it_first():
    #: These close the library first, or take the ShowDocument route already.
    own_way = {"RefreshSchLibFromDisk", "Lib_ReloadLibrary", "Lib_BatchRename"}
    late = {name for name, body in _LIB.items()
            if _OPEN in body and "ShowOpenLibrary(" not in body
            and "Client.ShowDocument(" not in body}
    assert late <= own_way
    assert sum("ShowOpenLibrary(" in b for b in _LIB.values()) > 25


def test_each_guard_sits_right_before_its_open():
    for name, body in _LIB.items():
        for m in re.finditer(r"If Not ShowOpenLibrary\((\w+)\) Then", body):
            after = body[m.end():m.end() + 260]
            assert re.match(r"\s*Begin\s*ResetParameters;", after), name
            assert f"'FileName', {m[1]})" in after, name


def test_showing_is_checked_and_never_opens():
    show = _UTILS["ShowOpenDocument"]
    assert "OpenObject" not in show and "Client.OpenDocument(" not in show
    assert show.index("Client.ShowDocument(") < show.index("Client.CurrentView")
    assert "LibraryIsCurrent(LibPath)" in _LIB["ShowOpenLibrary"]


def test_the_open_process_stays_as_the_fallback():
    forward = _LIB["BringLibraryForward"]
    assert forward.index("ShowOpenLibrary(") < forward.index(_OPEN)
    back = _UTILS["RestoreFocusedDoc"]
    assert back.index("ShowOpenDocument(") < back.index(_OPEN)


def test_a_library_walk_splits_its_filter_once():
    body = load(_ALT / "Generic.pas")["ProcessSchDocObjects"]
    library = body[:body.index("If Mode = 'delete' Then\n    Begin\n        SchBeginEdit(SchDoc")]
    assert library.index("SplitSchFilter(") < library.index("While MaxIter > 0")
    assert library.count("MatchesSplitFilter(") == 2
    assert "BuildObjectJson" not in library
    for name in ("Pieces", "PropNames", "PropKeys", "PropGates", "PropExtras",
                 "FltNames", "FltOps", "FltWanted", "FltUnsup", "FltGates", "FltExtras"):
        assert library.count(f"{name} := TStringList.Create") == 1
        assert library.count(f"{name}.Free") == 1


def _doc(i, **kw):
    return {"file_path": rf"C:\\p{i % 3}\\s{i}.SchDoc", "loaded": False, **kw}


def test_a_short_list_is_left_alone():
    docs = [_doc(i) for i in range(_LIST_ALL_UP_TO)]
    assert _loaded_first(docs) == docs


def test_a_long_list_keeps_loaded_and_unsaved_and_counts_the_rest():
    docs = [_doc(i) for i in range(100)] + [_doc(1, loaded=True), _doc(2, unsaved=True)]
    out = _loaded_first(docs)
    assert out[:2] == docs[-2:]
    assert out[2]["not_listed"] == 100 and sum(out[2]["folders"].values()) == 100
    assert len(out) == 3


def test_a_long_list_of_loaded_documents_gets_no_note():
    docs = [_doc(i, loaded=True) for i in range(100)]
    assert _loaded_first(docs) == docs
