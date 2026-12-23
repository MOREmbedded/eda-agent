# SPDX-License-Identifier: Apache-2.0
"""New workspace items: only in __Draft folders, only through the API. The
tool that clicked through Explorer is gone, and its name says where to go."""
from __future__ import annotations

import asyncio

import pytest

from eda_agent import retired_tools
from eda_agent.ui import explorer


def test_only_draft_paths_are_accepted():
    assert explorer.is_draft_path("Components/__Draft")
    assert explorer.is_draft_path("Components\\__Draft\\QPA9903")
    assert not explorer.is_draft_path("Components/Released")
    assert not explorer.is_draft_path("")


def test_a_retired_tool_answers_with_its_replacement_at_once():
    from eda_agent.server import mcp
    with pytest.raises(Exception, match="altium365_create_draft_from_file"):
        asyncio.run(mcp.call_tool("altium365_create_draft_item",
                                  {"folder": "Models/Symbols/__Draft"}))


def test_every_retired_name_is_gone_and_names_a_tool_that_exists():
    import re

    from eda_agent.server import mcp
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    from eda_agent.server import ensure_tools
    ensure_tools()
    names |= set(mcp._tool_manager._tools)
    for gone, instead in retired_tools.RETIRED.items():
        assert gone not in names
        told = re.findall(r"\b(?:altium365|lib|part|obj|sch|pcb|app|proj)_[a-z0-9_]+", instead)
        assert told and set(told) <= names, set(told) - names


def test_a_tool_that_exists_is_not_retired():
    assert retired_tools.instead_of("altium365_create_draft_from_file") == ""
