# SPDX-License-Identifier: Apache-2.0
"""Find Altium's MCP connectors without asking Altium anything.

Altium's MCP Server preferences page (Preferences > Data Management > MCP
Server) has an Install button per AI client that writes the connector
entries into that client's configuration file. Those entries are the only
published description of how to reach the server: they name the bridge
executable the extension ships (stdio) or the local URL (HTTP, the VS Code
tab). So the files Install writes are what this module reads, in order:

1. ``EDA_AGENT_ALTIUM_MCP_CONFIG``: a JSON file the user points at, for
   example the configuration block copied from that preferences page.
   Every server in it is taken as Altium's; the user said so.
2. Claude Desktop (the normal, the Microsoft Store and the per-profile
   ``Claude-Data`` builds), Claude Code (``~/.claude.json``), VS Code
   (``mcp.json``) and Codex (``~/.codex/config.toml``).

Two connectors are expected: the design one ("Altium Designer MCP":
schematic data, ERC, history, comments) and the symbol one ("SCH
Library"), which needs the MCP add-on licence feature. An entry is taken
as Altium's only when its name says so or its command lives in an Altium
extension folder; anything else that merely mentions Altium (third-party
servers do) is listed under ``ignored`` with the reason, never used.

Nothing here starts a process or opens a socket.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = ["Connector", "Discovery", "discover", "config_candidates",
           "DESIGN", "LIBRARY", "UNKNOWN"]

ENV_CONFIG = "EDA_AGENT_ALTIUM_MCP_CONFIG"
ENV_INSTANCE = "EDA_AGENT_ALTIUM_MCP_INSTANCE"
ENV_SWITCH = "EDA_AGENT_ALTIUM_MCP"

DESIGN = "design"
LIBRARY = "library"
UNKNOWN = "unknown"

#: Names Altium's Install button gives the two connectors, loosely: the
#: docs show them as "Altium Designer MCP" and "SCH Library", and a client
#: may store them slugged ("altium-designer-mcp", "sch_library").
_LIBRARY_NAME = re.compile(r"\bsch[\s_\-]*lib(rary)?\b|altium[\s_\-]*sch[\s_\-]*lib",
                           re.IGNORECASE)
_DESIGN_NAME = re.compile(r"altium[\s_\-]*designer([\s_\-]*mcp)?", re.IGNORECASE)
#: A command inside an Altium installation or extension folder that is
#: plainly an MCP program: what the extension's bridge looks like.
_ALTIUM_PATH = re.compile(r"[\\/]altium[^\\/]*[\\/]", re.IGNORECASE)


@dataclass
class Connector:
    """One way to reach one of Altium's MCP connectors."""

    name: str
    kind: str
    transport: str                      # "stdio" or "http"
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple:
        if self.transport == "http":
            return ("http", self.url.rstrip("/").lower())
        return ("stdio", os.path.normcase(self.command), tuple(self.args))

    def describe(self) -> dict[str, Any]:
        """What a caller may see: no header values, they can be tokens."""
        out: dict[str, Any] = {"name": self.name, "kind": self.kind,
                               "transport": self.transport,
                               "sources": list(self.sources)}
        if self.transport == "http":
            out["url"] = self.url
            if self.headers:
                out["headers"] = sorted(self.headers)
        else:
            out["command"] = self.command
            out["args"] = list(self.args)
            if self.env:
                out["env"] = sorted(self.env)
        return out


@dataclass
class Discovery:
    connectors: list[Connector] = field(default_factory=list)
    ignored: list[dict[str, str]] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    disabled: bool = False
    #: ExtensionsRegistry.xml files that list an MCP extension, and the
    #: ones that were read and do not.
    extension: dict[str, list[str]] = field(default_factory=dict)

    def by_kind(self, kind: str) -> Optional[Connector]:
        for c in self.connectors:
            if c.kind == kind:
                return c
        return None

    def describe(self) -> dict[str, Any]:
        return {"connectors": [c.describe() for c in self.connectors],
                "ignored": list(self.ignored),
                "searched": list(self.searched),
                "problems": list(self.problems),
                "disabled": self.disabled,
                "extension": dict(self.extension)}


def _kind_of(name: str) -> str:
    if _LIBRARY_NAME.search(name or ""):
        return LIBRARY
    if _DESIGN_NAME.search(name or ""):
        return DESIGN
    return UNKNOWN


def _is_altium_entry(name: str, entry: dict[str, Any]) -> tuple[bool, str]:
    """Whether a client-config entry is Altium's own server, and why not."""
    if _kind_of(name) != UNKNOWN:
        return True, ""
    command = str(entry.get("command") or "")
    if command and _ALTIUM_PATH.search(command) and "mcp" in command.lower():
        return True, ""
    text = " ".join([name, command, str(entry.get("url") or "")]).lower()
    if "altium" in text:
        return False, ("mentions Altium but is not Altium's MCP Server extension "
                       "(its name and command do not match the connectors that "
                       "Altium's Install button writes)")
    return False, ""


def config_candidates(environ: Optional[dict[str, str]] = None,
                      home: Optional[Path] = None) -> list[Path]:
    """Client configuration files Altium's Install button may have written."""
    env = os.environ if environ is None else environ
    home = Path(home) if home is not None else Path.home()
    appdata = Path(env.get("APPDATA") or home / "AppData" / "Roaming")
    local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
    out: list[Path] = [appdata / "Claude" / "claude_desktop_config.json"]
    # Per-profile builds keep their data under Claude-Data\<profile>\.
    out += sorted((local / "Claude-Data").glob("*/claude_desktop_config.json"))
    # Microsoft Store build.
    out += sorted((local / "Packages").glob(
        "Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"))
    if sys.platform == "darwin":
        out.append(home / "Library" / "Application Support" / "Claude"
                   / "claude_desktop_config.json")
    out += [home / ".claude.json",
            appdata / "Code" / "User" / "mcp.json",
            appdata / "Code - Insiders" / "User" / "mcp.json",
            home / ".codex" / "config.toml"]
    seen: set[str] = set()
    unique = []
    for p in out:
        k = os.path.normcase(str(p))
        if k not in seen:
            seen.add(k)
            unique.append(p)
    return unique


def _server_tables(path: Path, text: str) -> Iterable[dict[str, Any]]:
    """The name -> entry tables in one client configuration file."""
    if path.suffix.lower() == ".toml":
        try:
            import tomllib
        except ImportError:  # pragma: no cover - Python 3.11 has it
            return
        data = tomllib.loads(text)
        table = data.get("mcp_servers")
        if isinstance(table, dict):
            yield table
        return
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        return
    for key in ("mcpServers", "servers"):
        if isinstance(data.get(key), dict):
            yield data[key]
    # Claude Code keeps servers per project as well.
    projects = data.get("projects")
    if isinstance(projects, dict):
        for proj in projects.values():
            if isinstance(proj, dict) and isinstance(proj.get("mcpServers"), dict):
                yield proj["mcpServers"]
    # A single server object copied on its own.
    if not any(k in data for k in ("mcpServers", "servers", "projects")) and \
            ("command" in data or "url" in data):
        yield {path.stem: data}


def _connector(name: str, entry: dict[str, Any], source: str,
               instance: str) -> Optional[Connector]:
    url = str(entry.get("url") or entry.get("serverUrl") or "")
    kind = _kind_of(name)
    if url:
        headers = entry.get("headers") if isinstance(entry.get("headers"), dict) else {}
        return Connector(name=name, kind=kind, transport="http", url=url,
                         headers={str(k): str(v) for k, v in headers.items()},
                         sources=[source])
    command = str(entry.get("command") or "")
    if not command:
        return None
    args = [str(a) for a in (entry.get("args") or [])]
    if instance and "--instance-id" not in args:
        args += ["--instance-id", instance]
    env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
    return Connector(name=name, kind=kind, transport="stdio", command=command,
                     args=args, env={str(k): str(v) for k, v in env.items()},
                     sources=[source])


def _add(found: Discovery, conn: Connector) -> None:
    for have in found.connectors:
        if have.key == conn.key:
            for s in conn.sources:
                if s not in have.sources:
                    have.sources.append(s)
            if have.kind == UNKNOWN and conn.kind != UNKNOWN:
                have.kind = conn.kind
            return
    found.connectors.append(conn)


def _read(found: Discovery, path: Path, trust_all: bool, instance: str) -> None:
    found.searched.append(str(path))
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return
    except OSError as exc:
        found.problems.append(f"{path}: {exc}")
        return
    try:
        tables = list(_server_tables(path, text))
    except (ValueError, TypeError) as exc:
        found.problems.append(f"{path}: not readable as a client configuration ({exc})")
        return
    for table in tables:
        for name, entry in table.items():
            if not isinstance(entry, dict):
                continue
            ok, why = (True, "") if trust_all else _is_altium_entry(str(name), entry)
            if not ok:
                if why:
                    found.ignored.append({"name": str(name), "source": str(path),
                                          "reason": why})
                continue
            conn = _connector(str(name), entry, str(path), instance)
            if conn is not None:
                _add(found, conn)


#: An extension entry in ExtensionsRegistry.xml whose name or id says MCP.
_MCP_EXTENSION = re.compile(r"<[^>]*\bMCP[\s_\-]*Server\b|<[^>]*\"[^\"]*MCP[^\"]*\"",
                            re.IGNORECASE)


def extension_registries(environ: Optional[dict[str, str]] = None) -> list[Path]:
    """Altium's per-install ExtensionsRegistry.xml files."""
    env = os.environ if environ is None else environ
    root = Path(env.get("PROGRAMDATA") or r"C:\ProgramData") / "Altium"
    try:
        return sorted(root.glob("Altium Designer*/Extensions/ExtensionsRegistry.xml"))
    except OSError:
        return []


def _scan_extensions(found: Discovery, env: dict[str, str]) -> None:
    """Which installs list the MCP Server extension: a setup hint only."""
    listed, without = [], []
    for reg in extension_registries(env):
        try:
            text = reg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        (listed if _MCP_EXTENSION.search(text) else without).append(str(reg))
    found.extension = {"installed_in": listed, "not_in": without}


def discover(environ: Optional[dict[str, str]] = None,
             home: Optional[Path] = None) -> Discovery:
    """Every Altium MCP connector this machine's client configs describe."""
    env = os.environ if environ is None else environ
    found = Discovery()
    if (env.get(ENV_SWITCH) or "").strip().lower() in ("off", "0", "false", "no"):
        found.disabled = True
        return found
    instance = (env.get(ENV_INSTANCE) or "").strip()
    explicit = (env.get(ENV_CONFIG) or "").strip()
    if explicit:
        path = Path(os.path.expandvars(os.path.expanduser(explicit)))
        if not path.is_file():
            found.problems.append(f"{ENV_CONFIG} names {path}, which is not a file")
        else:
            _read(found, path, trust_all=True, instance=instance)
    for path in config_candidates(env, home):
        _read(found, path, trust_all=False, instance=instance)
    _scan_extensions(found, env)
    return found
