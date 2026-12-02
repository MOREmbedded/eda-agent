# SPDX-License-Identifier: Apache-2.0
"""Altium's own MCP server (the "MCP Server" extension, AD 26.5 and later).

Altium ships an MCP server inside Altium Designer that reads the
COMPILED schematic model: components, pins, nets, net classes,
differential pairs, variants, the sheet hierarchy and parameters, through
a sandboxed query engine that runs in the application. It also runs ERC
and reads the ERC configuration, highlights objects, reads A365 project
history and comments, and creates or updates schematic symbols. Its
schematic editing tools are experimental and off unless the user turns
them on. It has nothing for PCB, footprints, 3D or BOM.

eda-agent does not compete with it on the schematic reads it does well:
this package finds the connectors Altium's "Install" button wrote into
the user's AI client configuration, talks to them as an MCP client, and
lets eda-agent's own tools hand a question to the native server when it
is there and fall back to the DelphiScript bridge when it is not.

* :mod:`.discover` finds the connectors (client configs, an explicit
  config file, the extension's bridge executable).
* :mod:`.client` holds one live session per connector and calls tools.
* :mod:`.policy` sorts the native tools into reads and writes, so a write
  is only sent when the caller confirms it and never in read-only mode.
"""
from __future__ import annotations

# Submodules are imported by name (``from .discover import discover``): the
# package does not re-export a function called ``discover``, which would
# shadow the submodule of the same name.
__all__: list[str] = []
