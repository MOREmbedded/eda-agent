# SPDX-License-Identifier: Apache-2.0
"""Which of Altium's native tools read and which change something.

Altium's tools declare this themselves through the MCP tool annotations
(``readOnlyHint``, ``destructiveHint``); that is what its own docs say AI
clients use to decide when to ask. The annotation wins whenever it is
there. Without one, the name decides, from the verbs Altium's tool
reference uses, and a name that matches neither list counts as a write:
an unknown tool is asked about, not assumed harmless.

Three classes:

* ``read``: reads data, compiles (exactly what the Compile button does),
  drives the view (highlight, screenshot) or switches the instance.
* ``write``: comments, symbol creation, the experimental sheet editing.
* ``destructive``: a write that cannot be undone (deleting comments or
  threads, clearing a sheet, removing wiring).
"""
from __future__ import annotations

import re
from typing import Any, Optional

__all__ = ["READ", "WRITE", "DESTRUCTIVE", "classify", "is_experimental"]

READ = "read"
WRITE = "write"
DESTRUCTIVE = "destructive"

#: Tools whose last word is one of these only read.
_READ_SUFFIX = re.compile(
    r"_(list|details|find|verify|resolve|capture|highlight|run)$", re.IGNORECASE)
#: Collaboration verbs that change a thread even though "resolve" and
#: "list" share the shapes above.
_COMMENT_WRITE = re.compile(
    r"^ad_collaboration_comment(thread)?_(create|add|assign|resolve|edit)$",
    re.IGNORECASE)
_DESTRUCTIVE = re.compile(r"_(delete|clear)$", re.IGNORECASE)
#: Always reads, whatever the pattern says.
_READ_NAMES = {"switch_altium_instance", "ad_schematic_script_run",
               "ad_schematic_erc_run"}
#: Sheet tools that write ("Schematic editing (experimental)").
_EXPERIMENTAL = re.compile(
    r"^ad_schematic_(sheet_(details|verify|create|clear)|part_resolve|"
    r"component_\w+|wire_create|marker_create|wiring_delete|block_create)$",
    re.IGNORECASE)


def _hint(annotations: Any, name: str) -> Optional[bool]:
    if annotations is None:
        return None
    if isinstance(annotations, dict):
        value = annotations.get(name)
    else:
        value = getattr(annotations, name, None)
    return value if isinstance(value, bool) else None


def classify(name: str, annotations: Any = None) -> str:
    """``read``, ``write`` or ``destructive`` for one native tool."""
    read_only = _hint(annotations, "readOnlyHint")
    destructive = _hint(annotations, "destructiveHint")
    if read_only is True:
        return READ
    if read_only is False:
        # MCP's default for destructiveHint is True when not read-only.
        if destructive is False:
            return WRITE
        if destructive is True:
            return DESTRUCTIVE
        return DESTRUCTIVE if _DESTRUCTIVE.search(name) else WRITE
    if name in _READ_NAMES:
        return READ
    if _DESTRUCTIVE.search(name):
        return DESTRUCTIVE
    if _COMMENT_WRITE.search(name):
        return WRITE
    if _READ_SUFFIX.search(name):
        return READ
    return WRITE


def is_experimental(name: str) -> bool:
    """One of the "Schematic editing (experimental)" tools."""
    return bool(_EXPERIMENTAL.search(name))
