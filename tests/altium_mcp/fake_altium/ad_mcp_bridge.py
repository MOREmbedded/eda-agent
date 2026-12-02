# SPDX-License-Identifier: Apache-2.0
"""A stand-in for Altium's MCP bridge, for the tests: a stdio MCP server
with tools named and annotated the way Altium's tool reference names
them. It answers from canned data and never touches Altium.

``FAKE_ALTIUM_STATE`` names a file it appends each call to, so a test
can see what reached the "server"; ``FAKE_ALTIUM_DOWN=1`` makes every
tool answer the way Altium does when no instance is running.
"""
from __future__ import annotations

import base64
import json
import os
import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, ToolAnnotations

server = FastMCP("Altium Designer MCP")
READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
GONE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


def _log(name: str, args: dict) -> None:
    path = os.environ.get("FAKE_ALTIUM_STATE")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"tool": name, "args": args, "argv": sys.argv[1:]}) + "\n")


def _down() -> None:
    if os.environ.get("FAKE_ALTIUM_DOWN") == "1":
        raise RuntimeError("Altium Designer is not running: no live instance "
                           "serves this MCP server.")


@server.tool(annotations=READ)
def ad_design_project_list() -> dict:
    """List open projects."""
    _log("ad_design_project_list", {})
    _down()
    return {"projects": [{"name": "Demo.PrjPcb", "active": True}]}


@server.tool(annotations=READ)
def ad_schematic_summary_details(revision: str = "") -> dict:
    """Project overview."""
    _log("ad_schematic_summary_details", {"revision": revision})
    _down()
    return {"sheets": 3, "components": 42, "nets": 77,
            "power_rails": ["+3V3", "GND"], "source": revision or "working copy"}


@server.tool(annotations=READ)
def ad_schematic_screenshot_capture(sheet: str) -> ImageContent:
    """Capture a sheet."""
    _log("ad_schematic_screenshot_capture", {"sheet": sheet})
    return ImageContent(type="image", data=PNG, mimeType="image/png")


@server.tool(annotations=WRITE)
def ad_collaboration_commentthread_create(target: str, text: str) -> dict:
    """Create a comment thread."""
    _log("ad_collaboration_commentthread_create", {"target": target, "text": text})
    return {"thread": "T-1"}


@server.tool(annotations=GONE)
def ad_collaboration_commentthread_delete(thread: str) -> dict:
    """Delete a comment thread."""
    _log("ad_collaboration_commentthread_delete", {"thread": thread})
    return {"deleted": thread}


@server.tool()
def switch_altium_instance(instance_id: str = "") -> dict:
    """List or switch instances."""
    _log("switch_altium_instance", {"instance_id": instance_id})
    return {"instances": [{"id": "A1", "current": True}]}


if __name__ == "__main__":
    server.run("stdio")
