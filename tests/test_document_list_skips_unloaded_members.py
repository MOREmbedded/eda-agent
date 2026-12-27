# SPDX-License-Identifier: Apache-2.0
"""The document list can leave out the members the editor has not loaded.

A workspace of 895 documents took 2.5 to 2.8 s to list, every member
escaped into the reply, for callers that only asked what is open.
"""
import asyncio
import re
from pathlib import Path

import pytest

from eda_agent.tools import application
from tests.pascal_source import load

_ROOT = Path(__file__).resolve().parents[1]
_BODY = load(_ROOT / "scripts" / "altium" / "Application.pas")["App_GetOpenDocuments"]


def _doc(n, loaded=False):
    return {"file_name": f"s{n}.SchDoc", "file_path": rf"C:\w\p\s{n}.SchDoc",
            "document_kind": "SCH", "loaded": loaded, "modified": False}


class _Bridge:
    def __init__(self, docs, knows_loaded=True):
        self.docs, self.knows, self.calls = docs, knows_loaded, []

    async def send_command_async(self, command, params=None, **_):
        self.calls.append(dict(params or {}))
        mode = (params or {}).get("loaded", "") if self.knows else ""
        if not mode:
            return list(self.docs)
        out = [d for d in self.docs if d["loaded"]]
        left = len(self.docs) - len(out)
        if mode == "count" and left:
            out.append({"not_listed": left, "project_path": r"C:\w\p\p.PrjPcb"})
        return out


def _list(monkeypatch, bridge, **kw):
    monkeypatch.setattr(application, "get_bridge", lambda: bridge)
    tools = {}

    class _Mcp:
        def tool(self, *a, **k):
            def keep(fn):
                tools[fn.__name__] = fn
                return fn
            return keep

        def __getattr__(self, _name):
            return self.tool

    application.register_application_tools(_Mcp())
    return asyncio.run(tools["app_list_documents"](**kw))


def test_an_unloaded_member_is_passed_over_before_it_is_escaped():
    skip = re.search(r"If \(ServerDoc = Nil\) And \(OnlyLoaded <> ''\) Then", _BODY)
    assert skip
    assert skip.start() < _BODY.index("DM_DocumentKind") < _BODY.index("Parts.Add")


def test_the_count_restarts_for_each_project():
    assert _BODY.index("DM_Projects(I)") < _BODY.index("LeftOut := 0;") \
        < _BODY.index("DM_LogicalDocumentCount")


@pytest.mark.parametrize("knows", [True, False])
def test_a_long_list_reads_the_same_from_a_new_and_an_old_script(monkeypatch, knows):
    bridge = _Bridge([_doc(i, loaded=i < 3) for i in range(100)], knows)
    out = _list(monkeypatch, bridge)
    assert len(bridge.calls) == 1
    assert len(out) == 4
    assert out[-1]["not_listed"] == 97
    assert out[-1]["folders"] == {r"C:\w\p": 97}


def test_a_short_list_is_given_whole(monkeypatch):
    out = _list(monkeypatch, _Bridge([_doc(i, loaded=i < 3) for i in range(10)]))
    assert len(out) == 10 and not any("not_listed" in d for d in out)


def test_loaded_only_asks_altium_for_the_loaded_ones(monkeypatch):
    bridge = _Bridge([_doc(i, loaded=i < 3) for i in range(100)])
    assert len(_list(monkeypatch, bridge, loaded_only=True)) == 3
    assert bridge.calls == [{"loaded": "true"}]
