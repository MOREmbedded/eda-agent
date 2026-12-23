# SPDX-License-Identifier: Apache-2.0
"""Tools that were taken out, and what to use now.

A skill, a note or a session's memory can go on naming a tool long after it
is gone. "Unknown tool" sends the model looking for another way; the answer
here is the way.
"""
from __future__ import annotations

RETIRED = {
    "altium365_create_draft_item": (
        "It clicked through Altium's Explorer panel, was slow, and failed. Create a "
        "symbol or footprint item in a __Draft folder with "
        "altium365_create_draft_from_file (one API call, a few seconds; it also sets "
        "Name and Description), then open it from Explorer to edit it. A component "
        "item has no API route: the user creates it in Explorer."),
}


def instead_of(name: str) -> str:
    """What replaced the tool ``name``, or "" when it was not taken out."""
    return RETIRED.get(name, "")
