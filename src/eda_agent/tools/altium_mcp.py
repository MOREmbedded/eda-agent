# SPDX-License-Identifier: Apache-2.0
"""Altium's own MCP server, reached from eda-agent.

Altium Designer 26.5 and later can run an MCP server of its own (the "MCP
Server" extension) that answers schematic questions from the compiled
model inside the application: a whole-project summary, a sandboxed query
over components, pins, nets, net classes and differential pairs, ERC with
its configuration, highlighting, A365 history and comments, and symbol
creation in the open library editor. Those reads are native and need no
DelphiScript, so where the extension is there they are the better route.

These tools find it, list what it offers, and run its tools:

* ``altium_mcp_status``: is it installed and set up, which connectors,
  and what to do when it is not.
* ``altium_mcp_tools``: its tools, each marked read, write or
  destructive, and experimental where it is.
* ``altium_mcp_call``: run one of its tools. Reads run directly; a write
  needs ``confirm=True`` and is refused when EDA_AGENT_READONLY is set.

When it is missing, every answer names the eda-agent tools that do the
same job through the DelphiScript bridge, so the work carries on.
"""
from __future__ import annotations

from typing import Any, Optional

__all__ = ["register_altium_mcp_tools", "FALLBACKS", "SETUP_STEPS"]

#: eda-agent tools that answer the same question without the extension.
FALLBACKS: dict[str, tuple[str, ...]] = {
    "ad_design_project_list": ("app_list_documents", "app_get_project_files"),
    "ad_design_projectvariant_list": ("proj_get_active_variant",),
    "ad_schematic_summary_details": ("proj_get_hierarchy", "proj_find_component",
                                     "proj_get_declared_design_objects"),
    "ad_schematic_script_run": ("proj_get_connectivity_many",
                                "proj_get_component_info_many",
                                "proj_get_declared_design_objects"),
    "ad_schematic_screenshot_capture": ("app_screenshot",),
    "ad_schematic_erc_run": ("proj_compile", "proj_get_erc_violations"),
    "ad_schematic_erc_list": ("proj_get_erc_violations",),
    "ad_schematic_erc_details": ("proj_get_erc_levels",),
    "ad_schematic_object_highlight": ("proj_cross_probe",),
    "ad_library_symbol_find": ("part_search", "altium365_list_components"),
    "ad_library_symbolpinout_details": ("lib_get_pin_list", "lib_read_pin_table"),
    "ad_library_symbol_create": ("lib_create_ic_symbol",),
}

SETUP_STEPS = (
    "Needs Altium Designer 26.5 or later and the MCP add-on licence feature "
    "(License Management). The SCH Library connector needs the add-on feature; "
    "the design connector needs the 'Altium Designer MCP' feature.",
    "Extensions and Updates > search 'MCP Server' > Install, then restart "
    "Altium Designer.",
    "Preferences > Data Management > MCP Server: tick Enable MCP Server, open "
    "the Claude tab under Client Connections and click Install. That writes "
    "the connector entries eda-agent reads.",
    "Or copy the configuration block from that page into a JSON file and set "
    "EDA_AGENT_ALTIUM_MCP_CONFIG to its path.",
    "Optional: tick Experimental Tools for the sheet editing tools (also "
    "needs beta features on the Altium account).",
)


def _fallbacks(tool: str = "") -> dict[str, Any]:
    if tool:
        return {"fallback_tools": list(FALLBACKS.get(tool, ()))}
    return {"fallback_tools": {k: list(v) for k, v in FALLBACKS.items()}}


def _discover():
    from ..altium_mcp.discover import discover
    return discover()


def _not_set_up(found) -> dict[str, Any]:
    if found.disabled:
        reason = "Altium's MCP server is switched off here (EDA_AGENT_ALTIUM_MCP=off)."
    elif (found.extension or {}).get("installed_in"):
        reason = ("The MCP Server extension is installed, but no AI client "
                  "configuration has its connectors yet.")
    else:
        reason = "Altium's MCP Server extension was not found on this PC."
    return {"ok": False, "available": False, "reason": reason,
            "setup": list(SETUP_STEPS), "discovery": found.describe(),
            **_fallbacks()}


async def _tool_index(found, refresh: bool) -> tuple[dict[str, Any], dict[str, Any]]:
    """name -> (connector, tool) over every connector, and per-connector state."""
    from ..altium_mcp.client import list_tools
    index: dict[str, Any] = {}
    states: dict[str, Any] = {}
    for conn in found.connectors:
        got = await list_tools(conn, refresh=refresh)
        state = {"kind": conn.kind, "ok": got.get("ok", False)}
        if got.get("ok"):
            state["tools"] = len(got["tools"])
            if got.get("server"):
                state["server"] = {k: v for k, v in got["server"].items()
                                   if k != "instructions"}
            for tool in got["tools"]:
                index.setdefault(tool["name"], (conn, tool))
        else:
            state["reason"] = got.get("reason", "")
        states[conn.name] = state
    return index, states


def register_altium_mcp_tools(mcp) -> None:

    @mcp.tool()
    async def altium_mcp_status(connect: bool = True,
                                refresh: bool = False) -> dict[str, Any]:
        """Is Altium's own MCP server (AD 26.5+ "MCP Server" extension) set
        up here, and can eda-agent reach it?

        It answers schematic questions natively from the compiled model
        (project summary, a sandboxed query over components, pins, nets,
        classes and diff pairs, ERC and its configuration, highlighting,
        A365 history and comments, symbol creation). It has no PCB,
        footprint, 3D or BOM tools. When it is absent the answer lists the
        setup steps and the eda-agent tools that do the same job.

        Args:
            connect: also start each connector and count its tools (the
                first call starts Altium's bridge program).
            refresh: ask for the tool lists again instead of the cache.
        """
        found = _discover()
        if not found.connectors:
            return _not_set_up(found)
        out: dict[str, Any] = {"ok": True, "available": True,
                               "discovery": found.describe()}
        if connect:
            index, states = await _tool_index(found, refresh)
            out["connectors"] = states
            out["reachable"] = any(s["ok"] for s in states.values())
            if not out["reachable"]:
                out["ok"] = False
                out["reason"] = ("the connectors are configured but none answered; "
                                 "is Altium Designer running with Enable MCP Server "
                                 "ticked?")
                out.update(_fallbacks())
            else:
                from ..altium_mcp.policy import is_experimental
                out["experimental_tools"] = sorted(n for n in index if is_experimental(n))
        return out

    @mcp.tool()
    async def altium_mcp_tools(connector: str = "", refresh: bool = False,
                               schemas: bool = False) -> dict[str, Any]:
        """The tools Altium's own MCP server offers, each with its class
        (read, write, destructive), whether it is experimental, and the
        eda-agent tools that do the same job without it.

        Args:
            connector: ``design``, ``library`` or a connector name; empty for all.
            refresh: ask Altium again instead of using the few-minute cache.
            schemas: include each tool's input schema (long).
        """
        from ..altium_mcp.policy import classify, is_experimental
        found = _discover()
        if not found.connectors:
            return _not_set_up(found)
        index, states = await _tool_index(found, refresh)
        rows = []
        for name, (conn, tool) in sorted(index.items()):
            if connector and connector not in (conn.kind, conn.name):
                continue
            row = {"name": name, "connector": conn.name, "kind": conn.kind,
                   "class": classify(name, tool.get("annotations")),
                   "experimental": is_experimental(name),
                   "description": tool.get("description", "")}
            if name in FALLBACKS:
                row["fallback_tools"] = list(FALLBACKS[name])
            if schemas:
                row["input_schema"] = tool.get("input_schema", {})
            rows.append(row)
        ok = any(s["ok"] for s in states.values())
        out: dict[str, Any] = {"ok": ok, "connectors": states, "tools": rows}
        if not ok:
            out["reason"] = "no connector answered"
            out.update(_fallbacks())
        return out

    @mcp.tool()
    async def altium_mcp_call(tool: str, arguments: Optional[dict] = None,
                              confirm: bool = False,
                              timeout_s: float = 0) -> dict[str, Any]:
        """Run one tool of Altium's own MCP server (names start with ``ad_``,
        plus ``switch_altium_instance``).

        Reads run straight away. A tool that changes something (comments,
        symbol creation, the experimental sheet editing) is only sent with
        ``confirm=True``, and never when EDA_AGENT_READONLY is set; a
        destructive one (deleting comments, clearing a sheet) also says so
        in the preview. Altium's own errors come back as ``reason``. Start
        a session with ``ad_schematic_summary_details``; Altium's query
        tool expects it first.

        Args:
            tool: the native tool name, as ``altium_mcp_tools`` lists it.
            arguments: its arguments, per its input schema.
            confirm: send a tool that writes.
            timeout_s: seconds to wait; 0 for EDA_AGENT_ALTIUM_MCP_TIMEOUT_S.
        """
        from ..altium_mcp.client import call_tool
        from ..altium_mcp.policy import READ, classify, is_experimental
        from ..safety import READONLY_ENV
        import os
        found = _discover()
        if not found.connectors:
            out = _not_set_up(found)
            out.update(_fallbacks(tool))
            return out
        index, states = await _tool_index(found, refresh=False)
        if tool not in index:
            index, states = await _tool_index(found, refresh=True)
        if tool not in index:
            reachable = any(s["ok"] for s in states.values())
            reason = (f"Altium's MCP server has no tool {tool!r}"
                      if reachable else "no connector answered")
            return {"ok": False, "reason": reason, "connectors": states,
                    "known_tools": sorted(index)[:200], **_fallbacks(tool)}
        conn, spec = index[tool]
        cls = classify(tool, spec.get("annotations"))
        if cls != READ:
            if os.environ.get(READONLY_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
                return {"ok": False, "sent": False, "class": cls,
                        "reason": f"{tool} changes the design and {READONLY_ENV} is set"}
            if not confirm:
                note = ("nothing was sent; call again with confirm=True to send it")
                if cls == "destructive":
                    note = "it cannot be undone; " + note
                if is_experimental(tool):
                    note = ("experimental Altium tool, names and arguments may "
                            "change between releases; " + note)
                return {"ok": True, "sent": False, "class": cls, "tool": tool,
                        "connector": conn.name, "arguments": dict(arguments or {}),
                        "note": note}
        result = await call_tool(conn, tool, arguments or {},
                                 timeout=timeout_s if timeout_s and timeout_s > 0 else None)
        result.update({"tool": tool, "connector": conn.name, "class": cls})
        if not result.get("ok"):
            result.update(_fallbacks(tool))
        return result
