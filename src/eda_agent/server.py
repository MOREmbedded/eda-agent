# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 George Saliba <george.saliba@salitronic.com>
"""EDA Agent MCP Server - Main entry point + CLI subcommands."""

import argparse
import functools
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

# Run as ``python -m eda_agent.server`` this module is ``__main__``; a later
# ``import eda_agent.server`` (the dashboard does one) would otherwise load
# it a second time, a second server with its own tools.
if __name__ == "__main__":
    sys.modules.setdefault("eda_agent.server", sys.modules[__name__])

from .surface import BACKENDS, DEFAULT_BACKEND, DEFAULT_TOOLSET, TOOLSETS
from .config import get_config


def register_backend(mcp, backend: str = DEFAULT_BACKEND,
                     toolset: str = DEFAULT_TOOLSET) -> str:
    """Register one backend's tools on ``mcp`` (tools.register_backend).

    The tools package is imported here and not at the top of this module:
    it imports every tool module, seconds of work a server started to
    serve does after it has answered the client (see _register_tools).
    """
    from .tools import register_backend as register
    return register(mcp, backend, toolset)

logger = logging.getLogger("eda_agent")


class _ThreadAwareStdout:
    """sys.stdout wrapper that keeps the MAIN thread's writes on the
    real stdout (which the MCP server uses for JSON-RPC) but redirects
    every BACKGROUND-thread write to stderr.

    Lenient MCP clients (Claude Code) tolerate stray stdout bytes from
    the dashboard thread; strict clients (Codex) see a single non-JSON
    byte and close the transport. This wrapper makes the dashboard
    coexist with strict-stdio clients without disabling it -- any
    background-thread print() / write() lands on stderr where it's
    safe, while the main thread's MCP I/O stays untouched.
    """

    __slots__ = ("_real_stdout", "_real_stderr")

    def __init__(self, real_stdout, real_stderr):
        self._real_stdout = real_stdout
        self._real_stderr = real_stderr

    def _target(self):
        if threading.current_thread() is threading.main_thread():
            return self._real_stdout
        return self._real_stderr

    # Required stream methods. Delegating __getattr__ alone isn't safe
    # because some callers do isinstance checks / direct attribute peeks
    # before writing.
    def write(self, s):
        return self._target().write(s)

    def writelines(self, lines):
        return self._target().writelines(lines)

    def flush(self):
        return self._target().flush()

    def isatty(self):
        return self._target().isatty()

    def fileno(self):
        return self._target().fileno()

    @property
    def buffer(self):
        return self._target().buffer

    @property
    def encoding(self):
        return self._target().encoding

    @property
    def errors(self):
        return self._target().errors

    def __getattr__(self, name):
        return getattr(self._target(), name)


def _install_stdio_guard() -> None:
    """Replace sys.stdout with the thread-aware wrapper.

    Idempotent: a second call is a no-op. Captures the original stdout
    so the MCP main thread can keep writing JSON-RPC to it; everything
    on background threads falls through to stderr automatically.
    """
    if isinstance(sys.stdout, _ThreadAwareStdout):
        return
    sys.stdout = _ThreadAwareStdout(sys.stdout, sys.stderr)


def setup_logging() -> None:
    """Configure logging for the MCP server."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    )
    root = logging.getLogger("eda_agent")
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # A capped file in the workspace beside stderr, and secrets redacted
    # from both. Best-effort: a workspace that cannot be written never
    # stops the server.
    try:
        from .config import get_config
        from .server_log import install

        install(root, get_config().workspace_dir)
    except Exception:  # noqa: BLE001
        pass

    # A rotating, capped, secret-redacting file under %USERPROFILE%\EDA
    # Agent\logs\ (or EDA_AGENT_LOG_DIR), alongside the stderr handler
    # above. Best-effort: a disk or permissions problem here must not
    # stop the server, which already logs to stderr regardless.
    try:
        from .activity_log import install as install_activity_log
        install_activity_log(root)
    except OSError as exc:
        root.warning("could not set up the rotating log file: %s", exc)


# Which EDA tool this server drives. Resolved once, at import, from the
# environment so it is settled before the dashboard (which reads the
# registered tool set) or any subcommand touches ``mcp``. MCP clients select
# it in their server config's ``env``; the ``--backend`` CLI flag re-execs
# with this set for terminal use. Altium is the default so existing installs
# are unaffected.
ACTIVE_BACKEND = os.environ.get("EDA_AGENT_BACKEND", DEFAULT_BACKEND)
# Normalised here as registration does, since the server is named for it
# before its tools are registered.
ACTIVE_BACKEND = (ACTIVE_BACKEND or DEFAULT_BACKEND).strip().lower()
if ACTIVE_BACKEND not in BACKENDS:
    ACTIVE_BACKEND = DEFAULT_BACKEND

# Some MCP clients cap tool count or stall serializing hundreds of schemas
# at startup. EDA_AGENT_TOOLSET=minimal advertises only tool_catalog and
# tool_invoke while keeping every other tool reachable through them. The
# default stays "full" so existing installs are unaffected.
ACTIVE_TOOLSET = os.environ.get("EDA_AGENT_TOOLSET", DEFAULT_TOOLSET)

# WHY THERE ARE SERVER INSTRUCTIONS AT ALL.
#
# tool_catalog and tool_guide only help a caller who thinks to call them,
# and the recorded failures are precisely the ones where nobody did: a
# capability was reported ABSENT while the tool existed under another
# namespace, four times over. A tool description cannot fix that, because
# it is read only once the right tool has already been found. Server
# instructions are the one piece of text a client sees before choosing
# anything, so the pointer belongs here.
#
# Deliberately short. This is prepended to a client's context on every
# session, so it earns its place by covering the mistakes that actually
# happened and nothing else.
#
# And short enough to arrive whole: Claude Code passes on only the first
# CLIENT_INSTRUCTIONS_LIMIT characters. At 4,683 the preamble lost its
# end there, mid-word in the length rule, so the sentence saying a plain
# length is in the session's unit "whatever its description says" never
# reached a client reading descriptions that say mils (#448).
CLIENT_INSTRUCTIONS_LIMIT = 4096

# Altium only: it is the backend with tools that drive the interface. The
# week of 2026-09-19 produced three separate sessions that fell back to
# them after an API tool seemed to fail or be missing. Placement ended in
# the Place Part dialog and a crashed Altium, a text-frame delete in an
# interactive process waiting for a mouse drag, and a Design Item ID change
# in a plan to edit 1,499 symbols through the Properties panel. The API
# route existed for two of the three; the third was a real gap, now fixed.
# "Usually" is the accurate word, and a genuine gap is worth reporting.
# The paragraph then told sessions to ask the user before driving the
# interface, and they did: they asked George to click things they could
# click themselves. His rule (2026-10-23): the API route when there is
# one, otherwise the interface, without asking.
_UI_AUTOMATION_ALTIUM = (
    "API tools first, then the interface. The app_ tools that press\n"
    "buttons, pick menus and type into dialogs (app_menu, app_ui,\n"
    "app_drive_dialogs ...) come second. An API tool that seemed to fail\n"
    "or be missing has usually had a wrong argument or was not found, and\n"
    "driving a dialog instead has crashed Altium: first {reach} with\n"
    "what you are trying to do. When there is no API route,\n"
    "drive the interface yourself: never ask the user to click, pick a\n"
    "menu or press a button you can press. Answer every dialog you raise\n"
    "(app_screenshot, app_list_open_dialogs) as the task requires;\n"
    "needs_a_human marks one the driver will not answer blindly, not one\n"
    "for the user. Ask the user only for decisions. Say which step needed\n"
    "the interface: a missing API route gets fixed.\n"
    "\n"
)

_UI_AUTOMATION_PARAGRAPHS = {
    "altium": _UI_AUTOMATION_ALTIUM,
    "both": _UI_AUTOMATION_ALTIUM,
    "easyeda": "",
    "kicad": "",
}


#: The length rule, the same on every backend (lengths.py).
_UNITS = (
    "Lengths: each session works in one unit, mil or mm\n"
    "(length_units reads or sets it; mil unless set otherwise). A length\n"
    "whose name has no unit (x, width, hole_size) is in the session's\n"
    "unit, in arguments and replies, even where its description says\n"
    "mils. A name with a unit means it: thickness_mils is mils,\n"
    "thickness_mm may replace it, and replies rename such keys to the\n"
    "session's unit and say length_units. length_units beside a call's\n"
    "arguments sets the unit for that call alone.\n"
)

def build_server_instructions(
    toolset: str = DEFAULT_TOOLSET, backend: str = DEFAULT_BACKEND
) -> str:
    """The preamble, worded for the surface the client will actually see.

    Under the minimal toolset only tool_catalog and tool_invoke are
    advertised, so instructing a client to "call tool_guide" names
    something it cannot see. It stays reachable through tool_invoke, and
    saying which applies is the difference between guidance and a dead
    end for the clients that most need the guidance.

    What applies to one kind of document is not here: tool_guide gives
    it for a document_kind (briefings.py), and the line pointing there is
    left out for a backend that has no briefing.
    """
    from .briefings import KINDS, briefing
    if (toolset or DEFAULT_TOOLSET).strip().lower() == "minimal":
        reach = 'reach tool_guide through tool_invoke'
    else:
        reach = "call tool_guide"
    kinds = [k for k in KINDS if briefing(k, backend or DEFAULT_BACKEND)]
    briefed = (f"Before working on a document, {reach} with its\n"
               f"document_kind and no task ({', '.join(kinds)}):\n"
               "it gives what to know for that kind first.\n\n") if kinds else ""
    ui = _UI_AUTOMATION_PARAGRAPHS.get(
        (backend or DEFAULT_BACKEND).strip().lower(), _UI_AUTOMATION_ALTIUM)
    ui = ui.replace("{reach}", reach)
    altium = (backend or DEFAULT_BACKEND).strip().lower() in ("altium", "both")
    items = (
        "One call for many: nearly every tool takes items, a list of its own\n"
        "arguments, one dict per item; arguments beside it apply to all.\n"
        "Twenty arcs or ten pin renames are one call"
        + (" and one undo step in Altium\n"
           "(up to 200 items a request). The reply gives each item's result\n"
           "in order and which failed; items before a failure stay applied.\n"
           "A plural tool (pcb_place_arcs) takes its list directly.\n"
           if altium else
           ", not twenty. The reply lists\n"
           "each item's result in order.\n")
        + "A single call works as it always has.\n"
        "\n"
        "Call these tools through this connection.\n"
        "A script that starts eda-agent as its own MCP server is refused;\n"
        "many objects go in one call's items.\n"
        "\n")
    return (
        "Tools are grouped by the document they act on, and mixing them up\n"
        "is the most common error: lib_ acts on a .PcbLib or .SchLib, pcb_\n"
        "on an open .PcbDoc, sch_ on an open .SchDoc, obj_ on either by the\n"
        "object type it is given (eTrackObject: the active board). A board\n"
        "tool aimed at a library can resolve another open board and report\n"
        "success for work you never asked for.\n"
        "\n"
        f"Before concluding that this server cannot do something, {reach}\n"
        "with what you are trying to do"
        + (',\nand backend="altium" (or other backends\' dead ends come too)'
           if (backend or DEFAULT_BACKEND).strip().lower() == "altium" else "")
        + ".\nIt names the tool and what it needs first, the tool you probably\n"
        "meant and why it acts on another document, and what is impossible,\n"
        "with the reason. tool_catalog searches the surface by name or\n"
        "category.\n"
        "\n"
        + briefed
        + ui
        + items
        + _UNITS
        + "\n"
        "A reply carrying \"update\" means a newer eda-agent is out. Tell\n"
        "the user what is new and ask; call server_update(apply=True) only\n"
        "after they agree.\n"
    )


SERVER_INSTRUCTIONS = build_server_instructions(ACTIVE_TOOLSET, ACTIVE_BACKEND)


def _starts_to_serve(argv: list[str], as_main: bool) -> bool:
    """Whether this process was started to serve MCP on stdio: as the
    ``eda-agent`` command, ``python -m eda_agent`` or ``python -m
    eda_agent.server``, with no subcommand or ``serve``."""
    first = (argv[0] if argv else "").replace("\\", "/").lower()
    name = first.rsplit("/", 1)[-1]
    launched = (as_main or name in ("eda-agent", "eda-agent.exe", "eda-agent-script.py")
                or first.endswith("eda_agent/__main__.py"))
    if not launched:
        return False
    args = iter(argv[1:])
    for arg in args:
        if arg in ("--backend", "--toolset"):
            next(args, None)
            continue
        if arg.startswith("-"):
            continue
        return arg == "serve"
    return True


def _lists_path() -> Optional[Path]:
    """Where a server keeps its tool, prompt and resource lists for the
    next one to answer with (early.py)."""
    try:
        return (Path(get_config().workspace_dir) / "cache"
                / f"lists-{ACTIVE_BACKEND}-{ACTIVE_TOOLSET.strip().lower()}.json")
    except Exception:  # noqa: BLE001 - then the session answers them
        return None


# A server started to serve answers the client's initialize request here,
# before the MCP library is loaded (early.py): loading it took 15 to 35
# seconds on a busy machine, longer than a client waits for the answer.
_SERVING = _starts_to_serve(sys.argv, __name__ == "__main__")
if _SERVING:
    from . import early
    if early.should_answer(sys.argv):
        from . import __version__
        from .stdin_handle import private_stdin
        _client_in = private_stdin()
        early.answer(_client_in, sys.stdout.buffer,
                     name=f"eda-agent-{ACTIVE_BACKEND}", version=__version__,
                     instructions=SERVER_INSTRUCTIONS)
        early.relay(_client_in, sys.stdout.buffer, lists_path=_lists_path(),
                    key_parts=(__version__, ACTIVE_BACKEND, ACTIVE_TOOLSET))


def _compact_json(body):
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def add_update_notice(result, news):
    """Put ``news`` under ``update`` on a tool result: in the structured
    copy and in the JSON text copy when the reply is an object, else as a
    text block of its own. A reply that already says ``update`` is kept."""
    import json
    from mcp.types import TextContent
    blocks, structured = (result if isinstance(result, tuple) else (result, None))
    if not isinstance(blocks, list):
        return result
    if isinstance(structured, dict) and "update" not in structured:
        structured = {**structured, "update": news}
    out, placed = [], False
    for block in blocks:
        text = getattr(block, "text", None)
        if not placed and isinstance(text, str) and text[:1] == "{":
            try:
                body = json.loads(text)
            except ValueError:
                body = None
            if isinstance(body, dict):
                body.setdefault("update", news)
                block = block.model_copy(update={"text": _compact_json(body)})
                placed = True
        out.append(block)
    if not placed:
        out.append(TextContent(type="text", text=_compact_json({"update": news})))
    return (out, structured) if isinstance(result, tuple) else out


def _tool_fn(server, name: str):
    """The function behind tool ``name``, or None for an unknown tool."""
    try:
        tool = server._tool_manager.get_tool(name)
        fn = tool.fn if tool is not None else None
    except Exception:  # noqa: BLE001
        fn = None
    if fn is None:
        spec = (getattr(server, "hidden", {}) or {}).get(name)
        fn = getattr(spec, "fn", None)
    return fn


def _tool_params(server, name: str) -> Optional[set]:
    """The argument names ``name`` takes, or None for an unknown tool."""
    import inspect
    fn = _tool_fn(server, name)
    if fn is None:
        return None
    try:
        return set(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return None


def _takes_any(server, name: str) -> bool:
    """Whether ``name`` takes keyword arguments of any name."""
    import inspect
    fn = _tool_fn(server, name)
    try:
        return fn is None or any(p.kind is p.VAR_KEYWORD
                                 for p in inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return True


def _unknown_names(args: dict, params: set) -> list[str]:
    """Arguments the tool takes in no spelling. The server's own check
    drops them without a word, so a misspelt name, or a list given under
    the wrong key, ran as if it had not been given."""
    from . import lengths
    bad = []
    for key in args:
        if key in params or not isinstance(key, str):
            continue
        m = lengths._SUFFIX.match(key)
        if m and any(f"{m.group('stem')}_{s}" in params or m.group("stem") in params
                     for s in ("mils", "mil", "mm")):
            continue
        bad.append(key)
    return bad


def _takes_line(params: set) -> str:
    names = sorted(p for p in params if p != "items")
    return ", ".join(names[:40]) + (", ..." if len(names) > 40 else "")


def _whole_params(server, name: str) -> set:
    """The arguments ``name`` takes as whole numbers (``int``, optional or
    not), which a converted length reaches rounded."""
    import inspect
    import re
    fn = _tool_fn(server, name)
    try:
        params = inspect.signature(fn).parameters.values() if fn else ()
    except (TypeError, ValueError):
        return set()
    whole = set()
    for p in params:
        text = p.annotation if isinstance(p.annotation, str) else repr(p.annotation)
        if re.search(r"\bint\b", text) \
                and not re.search(r"float|bool|list|dict|tuple|Any|str", text):
            whole.add(p.name)
    return whole


def _text_as_values(server, name: str, args):
    """``args`` with a list, an object or a number that was given as its
    JSON text read into the value, where ``name`` takes one.

    The server's own argument check reads such text (a client often sends
    a list as its JSON text, and "5" becomes 5.0 for a float), but only
    after the lengths were converted. A pad list given as text in a mil
    session reached a millimetre tool as it was, and the reply was
    converted back: every number 39.37 times too large, and a 3D model
    reported as "of another package". Text an argument takes as text (a
    ``str``) is left alone.
    """
    import inspect
    import json
    import re
    fn = _tool_fn(server, name)
    if fn is None or not isinstance(args, dict):
        return args
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return args
    out = None
    for key, value in args.items():
        p = params.get(key)
        if p is None or not isinstance(value, str):
            continue
        hint = p.annotation if isinstance(p.annotation, str) else repr(p.annotation)
        holds = re.search(r"list|dict|tuple|Sequence|Mapping|Any", hint)
        if re.search(r"\bstr\b", hint) and not holds:
            continue
        try:
            read = json.loads(value)
        except ValueError:
            continue
        if isinstance(read, bool) or read is None or isinstance(read, str):
            continue
        if isinstance(read, (int, float)) and (
                holds or not re.search(r"\b(float|int)\b", hint)):
            continue
        if out is None:
            out = dict(args)
        out[key] = read
    return args if out is None else out


#: Beside any tool's own arguments: the document (and project) the call is
#: about, by full path. Altium's Ensure puts it in front, inside its
#: project, before the tool runs, or refuses and nothing runs (#428, #491).
TARGET_KEYS = ("target_document", "target_project")


def _take_target(name: str, arguments: dict) -> tuple[dict, Optional[dict]]:
    """The call's arguments without ``target_document`` / ``target_project``,
    and the target they named (None when they named none). tool_invoke's
    may be given in its own arguments or in the tool's."""
    from .bridge.path_spelling import backslashed

    def take(args: dict) -> tuple[dict, dict]:
        found = {}
        for key in TARGET_KEYS:
            value = args.get(key)
            if value is None or value == "":
                continue
            if not isinstance(value, str):
                raise ValueError(f"{key} is a full path, not {type(value).__name__}")
            found[key] = backslashed(value.strip())
        if not any(k in args for k in TARGET_KEYS):
            return args, found
        return {k: v for k, v in args.items() if k not in TARGET_KEYS}, found

    if not isinstance(arguments, dict):
        return arguments, None
    arguments, target = take(arguments)
    inner = arguments.get("arguments") if name == "tool_invoke" else None
    if isinstance(inner, dict):
        inner, also = take(inner)
        for key, value in also.items():
            if target.get(key, value) != value:
                raise ValueError(f"{key} is named twice, as {target[key]} and {value}")
            target[key] = value
        arguments = {**arguments, "arguments": inner}
    if target and str(ACTIVE_BACKEND).strip().lower() not in ("altium", "both"):
        raise ValueError(", ".join(target) + " names an Altium document; "
                         f"this server runs the {ACTIVE_BACKEND} backend")
    return arguments, (target or None)


async def _ensure_target(target: dict) -> None:
    """Have Altium put the call's target in front, or raise its refusal
    with the code, before the tool's first command."""
    from .bridge.altium_bridge import get_bridge
    from .bridge.exceptions import AltiumError
    try:
        await get_bridge().ensure_target_async(
            target.get("target_document", ""), target.get("target_project", ""))
    except AltiumError as exc:
        code = getattr(exc, "code", "") or "TARGET_FAILED"
        raise ValueError(f"{code}: {exc}") from exc


def _lengths_in(server, name: str, arguments: dict):
    """The call's arguments as the tool takes them, and how to read its
    reply: ``(arguments, plan)``. A tool run through another (tool_invoke,
    a family tool, a list of items) is converted as itself."""
    from . import lengths
    from .tools.folds import FOLDS, _BUILT
    arguments, unit = lengths.call_unit(arguments)
    # tool_invoke's arguments, a family tool's args, a list of items.
    arguments = _text_as_values(server, name, arguments)

    def one(tool: str, args: dict) -> dict:
        params = _tool_params(server, tool)
        if params is None or not isinstance(args, dict):
            return args
        args = _text_as_values(server, tool, args)
        bad = lengths.unknown_unit_names(args, params)
        if bad:
            raise ValueError(f"{tool} takes no {', '.join(bad)}")
        bad = [] if _takes_any(server, tool) else _unknown_names(args, params)
        if bad:
            raise ValueError(f"{tool} takes no argument {', '.join(bad)}; "
                             f"it takes {_takes_line(params)}")
        # A list given as a file is read here, so its lengths are
        # converted like the same list given inline.
        key = lengths.FILE_LISTS.get(tool)
        if key and args.get("file"):
            from .tools.pcb import items_from_file
            listed, refusal = items_from_file(args.get(key), args["file"], key)
            if refusal:
                raise ValueError(refusal["error"])
            args = {**{k: v for k, v in args.items() if k != "file"}, key: listed}
        converted = lengths.args_in(tool, args, unit, params,
                                    whole=_whole_params(server, tool))
        # A place Altium cannot hold wraps to the other side of the origin,
        # and one off a board's area cannot be reached again.
        far = lengths.out_of_reach(tool, converted, unit)
        if far:
            raise ValueError(far)
        return converted

    if name == "tool_invoke" and isinstance(arguments.get("arguments"), dict):
        inner = str(arguments.get("name") or "")
        if inner in _BUILT:
            converted, plan = _lengths_in(server, inner, arguments["arguments"])
            return {**arguments, "arguments": converted}, ("invoke", unit, inner, plan)
        docs = lengths.document_units(inner, arguments["arguments"])
        args = one(inner, arguments["arguments"])
        return {**arguments, "arguments": args}, ("invoke", unit, inner,
                                                  ("tool", unit, inner, args, docs))
    if name in _BUILT:
        key = FOLDS[name].key

        def member(call: dict):
            tool = _BUILT[name].get(str(call.get(key) or "").strip())
            if tool is None or not isinstance(call.get("args"), dict):
                return call, ("tool", unit, "", {})
            docs = lengths.document_units(tool, call["args"])
            args = one(tool, call["args"])
            return {**call, "args": args}, ("tool", unit, tool, args, docs)

        if isinstance(arguments.get("items"), list):
            done = [member(c) if isinstance(c, dict) else (c, ("tool", unit, "", {}))
                    for c in arguments["items"]]
            return ({**arguments, "items": [c for c, _ in done]},
                    ("items", unit, [p for _, p in done]))
        call, plan = member(arguments)
        return call, plan
    docs = lengths.document_units(name, arguments)
    args = one(name, arguments)
    return args, ("tool", unit, name, args, docs)


def _reply_lengths(body, plan):
    from . import lengths
    kind, unit = plan[0], plan[1]
    if kind == "tool":
        tool, args = plan[2], plan[3]
        if not tool:
            return {**body, lengths.OVERRIDE: unit} if isinstance(body, dict) else body
        return lengths.reply_in(tool, body, unit, args,
                                plan[4] if len(plan) > 4 else None)
    if kind == "invoke":
        if isinstance(body, dict) and "result" in body:
            return {**body, "result": _reply_lengths(body["result"], plan[3]),
                    lengths.OVERRIDE: unit}
        return body
    if kind == "items":
        if isinstance(body, dict) and isinstance(body.get("items"), list):
            items = [_reply_lengths(r, p) if i < len(plan[2]) else r
                     for i, (r, p) in enumerate(zip(body["items"], plan[2]))]
            return {**body, "items": items, lengths.OVERRIDE: unit}
        return body
    return body


def _format_result(result, plan):
    """Convert lengths and compact FastMCP's indented text in one pass."""
    blocks, structured = (result if isinstance(result, tuple) else (result, None))
    original = structured
    if plan is not None and isinstance(structured, dict):
        if set(structured) == {"result"}:
            structured = {"result": _reply_lengths(structured["result"], plan)}
        else:
            structured = _reply_lengths(structured, plan)
    if isinstance(blocks, list):
        out = []
        for block in blocks:
            text = getattr(block, "text", None)
            if isinstance(text, str) and text[:1] in ("{", "["):
                # A normal dict reply has two identical copies. Compare
                # against FastMCP's serialization before reusing the unit
                # conversion: wrapped lists and custom text can differ.
                if (len(blocks) == 1 and isinstance(original, dict)
                        and original.keys() != {"result"}
                        and text == _JSON.dump_json(original, indent=2).decode()):
                    compact = _JSON.dump_json(structured).decode()
                else:
                    try:
                        body = json.loads(text)
                    except ValueError:
                        out.append(block)
                        continue
                    if plan is not None:
                        body = _reply_lengths(body, plan)
                    compact = _compact_json(body)
                if plan is not None or len(compact) < len(text):
                    block = block.model_copy(update={"text": compact})
            out.append(block)
        blocks = out
    return (blocks, structured) if isinstance(result, tuple) else blocks


class _FirstLine:
    """A text stream that yields ``first`` and then the lines of ``rest``."""

    def __init__(self, first: str, rest) -> None:
        self._first, self._rest = first, rest

    def __aiter__(self):
        return self._lines()

    async def _lines(self):
        yield self._first
        async for line in self._rest:
            yield line


class _DropEarlyAnswer:
    """The session's output, less its answer to the copied initialize,
    written to the binary stream ``out``."""

    def __init__(self, out) -> None:
        self._out = out

    async def write(self, text: str):
        import anyio

        from . import early
        if early.drops(text.rstrip("\n")):
            return len(text)
        # Under the lock the relay answers with (early.write_line).
        await anyio.to_thread.run_sync(early.write_line, self._out,
                                       text.encode("utf-8"))
        return len(text)

    async def flush(self) -> None:
        pass


def _drop_answers_to_cancelled_requests() -> None:
    """A call the client cancels just as it finishes is answered twice:
    the cancel sends its error reply, then the finished call its own,
    which the MCP library refuses with an AssertionError that stops the
    whole server. The second answer is dropped instead; any other
    request answered twice still raises."""
    from mcp.shared.session import RequestResponder

    respond = RequestResponder.respond
    if getattr(respond, "_drops_after_cancel", False):
        return

    async def respond_unless_cancelled(self, response):
        if self._completed and self.cancelled:
            logging.getLogger("eda_agent").info(
                "request %s was cancelled; its late answer is dropped",
                self.request_id)
            return
        await respond(self, response)

    respond_unless_cancelled._drops_after_cancel = True
    RequestResponder.respond = respond_unless_cancelled


from mcp.server.fastmcp import FastMCP  # noqa: E402
from pydantic import TypeAdapter  # noqa: E402

_JSON = TypeAdapter(Any)


class _CompactFastMCP(FastMCP):
    """FastMCP whose tool results carry compact JSON text, and the news of
    a newer eda-agent on the first reply after it is found; requests are
    read from a private copy of standard input (stdin_handle.py).

    Both copies carry the session's length units and update notices.
    Only the text copy needs whitespace removed.
    """

    async def run_stdio_async(self) -> None:
        from io import TextIOWrapper

        import anyio
        from mcp.server.stdio import stdio_server

        from . import early
        from .stdin_handle import private_stdin

        _drop_answers_to_cancelled_requests()
        raw = early.state.stdin or private_stdin()
        stdin = anyio.wrap_file(TextIOWrapper(raw, encoding="utf-8", errors="replace"))
        stdout = None
        if early.state.out is not None:
            # The client was answered before the library loaded (early.py):
            # the session's answer to its copy of initialize is dropped.
            stdout = _DropEarlyAnswer(early.state.out)
        if early.state.first is not None:
            stdin = _FirstLine(early.state.first.decode("utf-8", "replace"), stdin)
        async with stdio_server(stdin=stdin, stdout=stdout) as (read_stream, write_stream):
            await self._mcp_server.run(read_stream, write_stream,
                                       self._mcp_server.create_initialization_options())

    # Until the tools are registered (_register_tools), everything that
    # reads them waits; the handshake does not.
    async def list_tools(self):
        await _tools_ready()
        return await super().list_tools()

    async def list_prompts(self):
        await _tools_ready()
        return await super().list_prompts()

    async def get_prompt(self, name, arguments=None):
        await _tools_ready()
        return await super().get_prompt(name, arguments)

    async def list_resources(self):
        await _tools_ready()
        return await super().list_resources()

    async def list_resource_templates(self):
        await _tools_ready()
        return await super().list_resource_templates()

    async def read_resource(self, uri):
        await _tools_ready()
        return await super().read_resource(uri)

    async def call_tool(self, name, arguments):
        await _tools_ready()
        logger.info("Tool call: %s", name)
        # A tool that was taken out answers with what replaced it, at once:
        # notes and skills written before then still name it.
        from .retired_tools import instead_of
        gone = instead_of(name)
        if gone:
            from mcp.server.fastmcp.exceptions import ToolError
            raise ToolError(f"{name} was removed. {gone}")
        # Lengths are given and returned in the session's unit; the tools
        # work in their own (lengths.py). Only the outermost call converts:
        # tool_invoke and the family tools call others through here.
        from . import lengths
        target = None
        if lengths.inside():
            plan = None
        else:
            # A document named beside the arguments is put in front first.
            arguments, target = _take_target(name, arguments or {})
            arguments, plan = _lengths_in(self, name, arguments or {})
        # Its commands to Altium take one turn together (Main.pas
        # ScanForRequestFile), and the turn passes on when it returns.
        from .bridge.altium_bridge import tool_call
        from .diag import usage
        started = time.monotonic()
        call: dict = {"tool": name}
        # Library edits wait until the workspace's rules are loaded
        # (rules_gate.py); the refusal carries them.
        from . import rules_gate
        gated = rules_gate.before_call(name, arguments)
        token = lengths.enter()
        try:
            with tool_call(name) as call:
                if target:
                    await _ensure_target(target)
                result = await super().call_tool(name, arguments)
            rules_gate.after_call(gated, name)
        except BaseException as exc:
            usage.get_recorder().record(
                _usage_name(name, arguments, call), arguments,
                ms=int((time.monotonic() - started) * 1000), error=exc)
            raise
        finally:
            lengths.leave(token)
        result = _format_result(result, plan)
        try:
            from . import updates
            news = updates.notice_once()
        except Exception:  # noqa: BLE001  news never breaks a tool
            news = None
        if news:
            result = add_update_notice(result, news)
        # Counted as sent, after compaction (_format_result): what the
        # model reads.
        usage.get_recorder().record(
            _usage_name(name, arguments, call), arguments, result,
            ms=int((time.monotonic() - started) * 1000))
        return result


def _usage_name(name: str, arguments, call) -> str:
    """The operation a call ran: the tool, or for a family tool or
    tool_invoke the member it reached (name_tool_call), as
    ``family/member``. A call over a list of items keeps the tool's
    own name."""
    inner = str((call or {}).get("tool") or "") if isinstance(call, dict) else ""
    if inner and inner != name:
        # pcb_calc reaching pcb_calc_impedance reads pcb_calc/impedance.
        if inner.startswith(name + "_"):
            inner = inner[len(name) + 1:]
        return f"{name}/{inner}"
    return name


def _entry_defers_tools() -> bool:
    from . import entry
    return entry.DEFER_TOOLS


# Create global FastMCP instance, named for the backend so a client that
# lists several eda-agent servers can tell them apart.
mcp = _CompactFastMCP(
    f"eda-agent-{ACTIVE_BACKEND.strip().lower() or DEFAULT_BACKEND}",
    instructions=SERVER_INSTRUCTIONS,
)
# Reported as eda-agent's version, as the early answer reports it.
from . import __version__ as _VERSION  # noqa: E402
mcp._mcp_server.version = _VERSION


def _with_list_changes(create):
    """The session says the tool list can change: a server whose tools
    differ from the lists answered for it says so (_save_lists)."""
    from mcp.server.lowlevel.server import NotificationOptions

    def options(notification_options=None, experimental_capabilities=None):
        return create(notification_options or NotificationOptions(tools_changed=True),
                      experimental_capabilities or {})
    return options


mcp._mcp_server.create_initialization_options = _with_list_changes(
    mcp._mcp_server.create_initialization_options)

# Registering the tools takes tens of seconds (a pydantic model and a JSON
# schema for each of several hundred tools), and an MCP client gives a
# server about 30 seconds to answer its first message. A server started to
# serve therefore answers first and registers in the background
# (serve_mcp); the tool list, tool calls and prompts wait until it is done
# (_CompactFastMCP). Imported for anything else, tests included, it
# registers here, so ``mcp`` holds every tool once the import returns.
_TOOLS_READY = threading.Event()
_TOOLS_FAILED: list[str] = []
_REGISTERING = threading.Lock()


def _register_tools() -> None:
    """Register the selected backend's tools on ``mcp``, once."""
    global ACTIVE_BACKEND
    with _REGISTERING:
        if _TOOLS_READY.is_set():
            return
        try:
            # The normalised name: an unrecognised value falls back to the
            # default.
            ACTIVE_BACKEND = register_backend(mcp, ACTIVE_BACKEND, ACTIVE_TOOLSET)
        except BaseException as exc:  # noqa: BLE001 - told to every caller
            logger.exception("The tools failed to register")
            _TOOLS_FAILED.append(f"{type(exc).__name__}: {exc}")
        finally:
            _TOOLS_READY.set()


async def _list_results() -> dict:
    """The four lists as the session answers them."""
    from mcp import types

    server = mcp._mcp_server
    requests = {
        "tools/list": types.ListToolsRequest(method="tools/list"),
        "prompts/list": types.ListPromptsRequest(method="prompts/list"),
        "resources/list": types.ListResourcesRequest(method="resources/list"),
        "resources/templates/list": types.ListResourceTemplatesRequest(
            method="resources/templates/list"),
    }
    results = {}
    for method, request in requests.items():
        handler = server.request_handlers.get(type(request))
        if handler is None:
            continue
        reply = await handler(request)
        results[method] = reply.root.model_dump(by_alias=True, mode="json",
                                                exclude_none=True)
    return results


def _save_lists() -> None:
    """Keep the lists for the next server (early.py), and tell the client
    when one it was answered with from the saved lists has changed."""
    from . import __version__, early
    import anyio

    path = _lists_path()
    if path is None or _TOOLS_FAILED:
        return
    results = anyio.run(_list_results)
    try:
        early.save_lists(path, early.lists_key(__version__, ACTIVE_BACKEND, ACTIVE_TOOLSET),
                         results)
    except OSError as exc:
        # Another server is reading them; the client is still told below.
        logger.info("Could not keep the tool lists for the next server: %s", exc)
    notices = {"tools/list": "notifications/tools/list_changed",
               "prompts/list": "notifications/prompts/list_changed",
               "resources/list": "notifications/resources/list_changed",
               "resources/templates/list": "notifications/resources/list_changed"}
    sent = set()
    for method, given in list(early.state.served.items()):
        notice = notices[method]
        if results.get(method) != given and notice not in sent and early.state.out:
            sent.add(notice)
            logger.info("The %s given from the saved lists changed; telling the client", method)
            early.write_line(early.state.out, json.dumps(
                {"jsonrpc": "2.0", "method": notice}).encode("utf-8") + b"\n")


def _register_and_save_lists() -> None:
    _register_tools()
    try:
        _save_lists()
    except Exception:  # noqa: BLE001 - the next server answers from its own
        logger.exception("Could not keep the tool lists for the next server")


def wait_for_tools(timeout: Optional[float] = None) -> bool:
    """Whether the tools are registered, waiting up to ``timeout`` seconds."""
    return _TOOLS_READY.wait(timeout)


async def _tools_ready() -> None:
    if not _TOOLS_READY.is_set():
        import anyio
        await anyio.to_thread.run_sync(_TOOLS_READY.wait)
    if _TOOLS_FAILED:
        raise RuntimeError(f"eda-agent's tools failed to register: {_TOOLS_FAILED[0]}. "
                           "The server log has the traceback.")



def ensure_tools() -> str:
    """Register the backend's tools if this process skipped them at
    import; return the normalised backend.

    A CLI command that never serves tools (``update``, ``scripts-path``,
    the profile and standards commands) skips the registration at import
    (eda_agent.entry); the dashboard and board actions call this before
    they read ``mcp``. A serving process registers in the background
    (serve_mcp): wait for it with wait_for_tools.
    """
    if not _SERVING:
        _register_tools()
    return ACTIVE_BACKEND


# Imported for anything but serving, tests included, the tools register
# here, unless eda_agent.entry marked a command that never reads them.
if _entry_defers_tools():
    from .core.backends import set_active_backend as _set_active_backend
    _set_active_backend(ACTIVE_BACKEND)
elif not _SERVING:
    _register_tools()


def _probe_port_owner(host: str, port: int) -> Optional[int]:
    """Return the OS pid that owns ``host:port`` if it's already bound, else None.

    Used at startup to detect the orphan-MCP-server situation: a previous
    eda-agent instance failed to exit on stdio EOF and is still holding
    port 8766, so this new instance's Flask thread will silently fail to
    bind. Surfacing the owning pid + a kill hint turns a confusing
    "dashboard not loading new endpoints" experience into one obvious fix.
    """
    try:
        import psutil  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        for conn in psutil.net_connections(kind="tcp"):
            la = conn.laddr
            if la and la.port == port and conn.status == "LISTEN":
                return conn.pid
    except (psutil.AccessDenied, OSError):
        return None
    return None


def _dashboard_disabled_via_env() -> bool:
    """Check the env vars that opt out of the dashboard.

    Accepts any of:
      EDA_AGENT_NO_DASHBOARD=1      (original name)
      EDA_AGENT_DISABLE_DASHBOARD=1 (alias requested in GH issue #4)
      EDA_AGENT_HEADLESS=1          (alias)
    Reading all three keeps existing setups working while matching the
    naming pattern users / docs may have settled on.
    """
    import os
    for key in ("EDA_AGENT_NO_DASHBOARD",
                "EDA_AGENT_DISABLE_DASHBOARD",
                "EDA_AGENT_HEADLESS"):
        if os.environ.get(key, "").strip() in ("1", "true", "yes", "on"):
            return True
    return False


def _take_over_dashboard(host: str, port: int, owner_pid: int,
                         wait: float = 6.0) -> bool:
    """Ask the dashboard holding the port to stop when this copy's code is
    newer, and wait for the port. False when it is as new or newer, or too
    old to be asked (it predates the handover and keeps the port until its
    session ends)."""
    import json
    import time
    import urllib.request
    from .web.dashboard import code_stamp
    base = f"http://{host}:{port}"
    try:
        with urllib.request.urlopen(base + "/api/dashboard/info", timeout=2) as r:
            theirs = float(json.loads(r.read()).get("code") or 0)
    except Exception:                                    # noqa: BLE001
        logger.info("dashboard on port %s (pid %s) is too old to hand over", port, owner_pid)
        return False
    mine = code_stamp()
    if mine <= theirs:
        return False
    try:
        req = urllib.request.Request(base + "/api/dashboard/yield", method="POST",
                                     data=json.dumps({"code": mine}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=2) as r:
            if not json.loads(r.read()).get("yielding"):
                return False
    except Exception:                                    # noqa: BLE001
        return False
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if _probe_port_owner(host, port) in (None, os.getpid()):
            logger.info("dashboard on port %s handed over by pid %s", port, owner_pid)
            return True
        time.sleep(0.2)
    return False


def _spawn_dashboard_background(host: str, port: int) -> "Optional[object]":
    """Start the local web dashboard on a background thread.

    Two ways the dashboard runs:
      1. Auto-spawned in-process when MCP starts (this function) -- the
         common case when the user opens Claude with the MCP server.
         Dies when MCP exits.
      2. Manually via `eda-agent dashboard --port 8766` in a terminal --
         a standalone process the user controls.

    Returns the Werkzeug server handle so the caller can ``.shutdown()``
    it on stdio EOF. Werkzeug's request-handler threads aren't daemonic,
    so without the explicit shutdown the process can't exit and the
    next /mcp reconnect ends up with port 8766 still held by the orphan.
    """
    import os
    import threading

    if _dashboard_disabled_via_env():
        logger.info("dashboard disabled via env var (no/disable/headless)")
        return None

    # If port is already bound -- probably a manually-launched standalone
    # `eda-agent dashboard` -- skip with an info log. The MCP server
    # works fine without an in-process dashboard.
    owner_pid = _probe_port_owner(host, port)
    if owner_pid is not None and owner_pid != os.getpid()             and not _take_over_dashboard(host, port, owner_pid):
        logger.info(
            "dashboard already running on port %s (pid %s) -- not "
            "spawning another. http://%s:%s/", port, owner_pid, host, port,
        )
        return {"already_running": True, "owner_pid": owner_pid}

    server_holder: dict[str, object] = {}

    def _run():
        try:
            from werkzeug.serving import make_server
            from .web.dashboard import create_app
            app = create_app()
            import logging as _log
            _log.getLogger("werkzeug").setLevel(_log.WARNING)
            srv = make_server(host, port, app, threaded=True)
            server_holder["srv"] = srv
            from .web import dashboard as _dash
            _dash.SHUTDOWN["stop"] = srv.shutdown
            srv.serve_forever()
        except OSError as e:
            logger.warning("dashboard could not bind %s:%s (%s)",
                           host, port, e)
        except Exception as e:
            logger.warning("dashboard background thread crashed: %s", e)

    t = threading.Thread(target=_run, name="dashboard-server", daemon=True)
    t.start()
    logger.info("dashboard scheduled on http://%s:%s/", host, port)
    server_holder["thread"] = t
    return server_holder


def serve_mcp(no_dashboard: bool = False) -> int:
    """Start the MCP server on stdio. This is the default mode -- it's
    what an MCP-compatible client calls when it invokes `eda-agent` with no args.

    Passing ``no_dashboard=True`` (or setting any of the supported env
    vars listed in ``_dashboard_disabled_via_env``) skips the dashboard
    background thread entirely. Strict MCP clients (Codex, MCP CLI, etc)
    do not tolerate ANY noise on stdio, and even with the dashboard
    running silently a stray print from a transitive import can corrupt
    the JSON-RPC stream. Headless mode is the safe default for those
    clients.
    """
    # CRITICAL ORDER: install the thread-aware stdio guard BEFORE any
    # other module gets a chance to print. Strict MCP stdio clients
    # (Codex etc) close the transport on the first non-JSON byte. The
    # guard sends background-thread writes to stderr while keeping the
    # main thread's stdout intact for the MCP JSON-RPC stream.
    _install_stdio_guard()
    sys.stdout.flush()

    from . import launch_guard
    launcher = launch_guard.script_launcher()
    if launcher:
        print(launch_guard.refusal(launcher), file=sys.stderr, flush=True)
        return 2

    # The tools register while the client is answered (see _register_tools).
    if not _TOOLS_READY.is_set():
        threading.Thread(target=_register_and_save_lists, name="register-tools",
                         daemon=True).start()

    setup_logging()
    logger.info("Starting EDA Agent MCP Server")

    config = get_config()
    config.ensure_workspace()
    logger.info("Workspace directory: %s", config.workspace_dir)

    # Trim the logs, old checkpoints and old screenshots. Off the main
    # thread so a large prune never delays the MCP handshake.
    from . import housekeeping
    threading.Thread(target=housekeeping.run, args=(config.workspace_dir,),
                     name="workspace-housekeeping", daemon=True).start()

    # Copies of unsaved library edits (Altium's Auto Save output and edit
    # cache), when ~/.eda-agent/edit_backup.json enables it. One watcher per
    # backup folder however many servers run; it never talks to Altium.
    try:
        from . import edit_backup
        edit_backup.start_background(Path(config.workspace_dir))
    except Exception:  # noqa: BLE001 - a backup problem never stops the server
        logger.exception("edit backup watcher did not start")

    # Record this server and warn (stderr only) about others on the same
    # workspace. Never refuses and never stops anything: several sessions
    # at once are allowed. app_ping and app_get_status repeat the warning.
    from . import server_registry
    server_registry.register(config.workspace_dir)

    # Everything else a server sets up beside its tools runs off the main
    # thread, so the client's first message is answered without waiting on
    # it: the COM library the panel scroller loads, the dashboard's web
    # server and the update check took seconds there on a busy machine,
    # inside the 30 seconds a client gives a server to answer.
    dash_holder: list = []

    def start_extras() -> None:
        try:
            # The first 3D model would otherwise wait on a cold CadQuery import.
            from .design.models3d import warm_cadquery
            warm_cadquery()
            # Once a day at most, while the server runs: a newer eda-agent is
            # then reported on the next tool reply and by app_ping and
            # app_context, never installed unasked.
            from . import updates
            updates.start_background_check()
            # Altium never runs the panel's own wheel events, so the server
            # scrolls the Config tab while the cursor is over it.
            from .ui import panel_wheel
            panel_wheel.start()
            duplicate = server_registry.duplicate_warning(
                server_registry.others(config.workspace_dir))
            if duplicate:
                logger.warning("%s", duplicate)
            # The web dashboard, in-process. Skipped for headless / strict
            # MCP clients that can't tolerate dashboard side-effects.
            if no_dashboard or _dashboard_disabled_via_env():
                logger.info("headless mode -- dashboard not started")
            else:
                dash_holder.append(_spawn_dashboard_background(host="127.0.0.1", port=8766))
        except Exception:  # noqa: BLE001 - none of these is needed to serve
            logger.exception("A startup step beside the tools failed")

    threading.Thread(target=start_extras, name="startup-extras", daemon=True).start()

    code = 0
    try:
        code = _run_stdio(lambda: mcp.run(transport="stdio"))
    finally:
        dash = dash_holder[0] if dash_holder else None
        # Shut down the in-process Werkzeug server so the process can
        # actually exit. Werkzeug's request-handler threads aren't
        # daemonic, so without this they keep the process alive past
        # stdio-EOF and the next /mcp reconnect ends up with port 8766
        # still held by the orphan.
        if dash and isinstance(dash, dict):
            srv = dash.get("srv")
            try:
                if srv is not None and hasattr(srv, "shutdown"):
                    srv.shutdown()  # type: ignore[attr-defined]
            except Exception as e:
                logger.debug("dashboard shutdown raised: %s", e)
        # Before _exit, which skips atexit. A record left by a crash is
        # removed by the next server that reads the folder.
        server_registry.unregister(config.workspace_dir)
        import os as _os
        _os._exit(code)
    return code


def _run_stdio(run) -> int:
    """Run the MCP loop and say what ended it: 0 when the client closed the
    connection, 1 with the error on stderr and in the server log when the
    loop raised.

    serve_mcp leaves through os._exit, which prints no traceback. An error
    in the loop therefore ended the server with exit code 0 and not a
    word, and to the client a server that had died looked like one that
    was slow to start.
    """
    try:
        run()
    except Exception:
        logger.exception("The MCP server stopped on an error")
        try:
            sys.stderr.flush()
        except Exception:  # stderr closed with the client: nothing to flush
            pass
        return 1
    return 0


def _start_again(command: list[str]) -> int:
    """Run the server again with the environment as it now is, keeping the
    client's connection.

    On Windows os.execv does not replace the process: it starts a new one
    and ends this one. An MCP client holds the pipes of the process it
    started, so its connection ended there, and the new server read a
    closed input and left without a word; the client waited out its whole
    connect limit. There the new server runs as a child on this process's
    own stdin and stdout, and this one stays until it ends and passes its
    exit code on. Elsewhere execv replaces the process and the pipes stay.
    """
    if os.name != "nt":
        os.execv(command[0], command)
    import subprocess

    from .noconsole import no_window
    try:
        # No stdin, stdout or stderr given: the child reads and writes the
        # client's own pipes.
        return subprocess.call(command, **no_window())
    except KeyboardInterrupt:
        return 130


def _run_review(args) -> int:
    """Handle ``eda-agent review <file>`` -- offline fallback review.

    This is the opt-in, no-Altium fallback (component-level checks only); it
    is NOT the preferred review path. It is disabled unless the caller passes
    ``--offline`` or sets ``EDA_AGENT_HEADLESS_REVIEW=1``.

    Exit code: 0 clean, 1 if any finding at/above ``--fail-on`` (so CI fails
    the build), 2 if disabled or the file could not be read.
    """
    from .fileio.review import (
        ERROR,
        HEADLESS_DISABLED_MESSAGE,
        headless_review_enabled,
        review_project_file,
        to_sarif,
    )

    if not (getattr(args, "offline", False) or headless_review_enabled()):
        print(f"ERROR: {HEADLESS_DISABLED_MESSAGE}", file=sys.stderr)
        return 2

    try:
        report = review_project_file(args.file)
    except (ValueError, OSError) as e:
        print(f"ERROR: cannot read {args.file}: {e}", file=sys.stderr)
        return 2

    if getattr(args, "sarif", False):
        import json as _json
        from . import __version__ as _ver
        print(_json.dumps(to_sarif(report, tool_version=_ver), indent=2))
    elif getattr(args, "json", False):
        import json as _json
        print(_json.dumps(report, indent=2))
    else:
        s = report["summary"]
        print(f"Reviewed {report['file']}")
        if "sheet_count" in report:  # project review
            print(f"  {report['sheet_count']} sheet(s), "
                  f"{report['component_count']} components")
        elif "document" in report:  # single schematic sheet
            doc = report["document"]
            print(f"  {doc.get('title') or '(untitled)'}  "
                  f"rev {doc.get('revision') or '-'}  --  "
                  f"{report['component_count']} components, "
                  f"{len(report.get('net_names', []))} named nets")
        else:  # library review
            print(f"  {report['component_count']} library components")
        print(f"  {s.get('error', 0)} error(s), {s.get('warning', 0)} "
              f"warning(s), {s.get('info', 0)} info")
        for f in report["findings"]:
            tag = f["designator"] or "-"
            sheet = f" ({f['sheet']})" if f.get("sheet") else ""
            print(f"  [{f['severity'].upper():7}] {tag:6} {f['check']}: "
                  f"{f['message']}{sheet}")
    # Gating: exit 1 if any finding at or above the --fail-on threshold.
    # Default "error" preserves the prior behavior.
    fail_on = getattr(args, "fail_on", "error")
    order = {"info": 0, "warning": 1, "error": 2}
    if fail_on == "never":
        return 0
    threshold = order.get(fail_on, 2)
    s = report["summary"]
    triggered = sum(
        s.get(sev, 0) for sev, rank in order.items() if rank >= threshold
    )
    return 1 if triggered > 0 else 0


def _offline_gate_ok(args) -> bool:
    """Shared opt-in check for the offline (no-Altium) CLI fallbacks."""
    from .fileio.review import (
        HEADLESS_DISABLED_MESSAGE,
        headless_review_enabled,
    )
    if getattr(args, "offline", False) or headless_review_enabled():
        return True
    print(f"ERROR: {HEADLESS_DISABLED_MESSAGE}", file=sys.stderr)
    return False


def _run_bom(args) -> int:
    """Handle ``eda-agent bom <file>`` -- offline consolidated BOM.

    Opt-in, no-Altium fallback. Exit 0 on success, 2 if disabled/unreadable.
    """
    if not _offline_gate_ok(args):
        return 2
    from .fileio.bom import bom_from_file, bom_to_csv

    try:
        lines = bom_from_file(args.file)
    except (ValueError, OSError) as e:
        print(f"ERROR: cannot read {args.file}: {e}", file=sys.stderr)
        return 2
    if not lines:
        from .fileio.bom import EMPTY_BOM_WARNING
        print(f"WARNING: {args.file}: {EMPTY_BOM_WARNING}", file=sys.stderr)

    if getattr(args, "csv", False):
        print(bom_to_csv(lines), end="")
    elif getattr(args, "json", False):
        import json as _json
        print(_json.dumps(lines, indent=2))
    else:
        parts = sum(ln["quantity"] for ln in lines)
        print(f"BOM for {args.file}: {len(lines)} line(s), {parts} parts")
        for ln in lines:
            print(f"  {ln['quantity']:3}x  {', '.join(ln['designators']):24}  "
                  f"{ln['value'] or '-':10}  {ln['mpn'] or '-'}")
    return 0


def _run_netlist(args) -> int:
    """Handle ``eda-agent netlist <file>`` -- offline netlist + connectivity.

    Opt-in, no-Altium fallback. Reconstructs the netlist geometrically and
    runs connectivity ERC. Exit 0 clean, 1 if any connectivity finding at/
    above ``--fail-on``, 2 if disabled/unreadable.
    """
    if not _offline_gate_ok(args):
        return 2
    from .fileio.netlist_solver import solve_schematic_nets
    from .fileio.review import review_connectivity

    try:
        solved = solve_schematic_nets(args.file)
    except (ValueError, OSError, KeyError) as e:
        print(f"ERROR: cannot solve {args.file}: {e}", file=sys.stderr)
        return 2

    findings = review_connectivity(solved)
    if getattr(args, "sarif", False):
        import json as _json
        from . import __version__ as _ver
        from .fileio.review import to_sarif
        report = {"file": str(args.file), "findings": findings}
        print(_json.dumps(to_sarif(report, tool_version=_ver), indent=2))
    elif getattr(args, "json", False):
        import json as _json
        print(_json.dumps({"nets": {n: [f"{m['component']}.{m['pin']}"
                                        for m in v]
                                    for n, v in solved["nets"].items()},
                           "findings": findings}, indent=2))
    else:
        print(f"Netlist for {args.file}: {len(solved['nets'])} nets, "
              f"{len(solved['pin_nets'])} pins")
        for f in findings:
            tag = f["designator"] or "-"
            print(f"  [{f['severity'].upper():7}] {tag:6} {f['check']}: "
                  f"{f['message']}")

    fail_on = getattr(args, "fail_on", "error")
    if fail_on == "never":
        return 0
    order = {"info": 0, "warning": 1, "error": 2}
    threshold = order.get(fail_on, 2)
    triggered = any(order.get(f["severity"], 2) >= threshold for f in findings)
    return 1 if triggered else 0


def command_groups() -> list[tuple[str, tuple[str, ...]]]:
    """Section headings for `eda-agent --help`, in the order shown.

    argparse has no notion of grouping subcommands: every add_parser
    lands in one flat list in call order, and at 43 commands that list
    reads as one undifferentiated block. Only membership lives here --
    the one-line help strings stay on the parsers that declare them, so
    there is nothing to keep in sync but the names, and
    test_cli_command_groups fails on a name that is in neither place.
    """
    # Generated from the same table the parser generates them from, so
    # adding a calculator does not also mean editing this list.
    from . import cli

    return [
        ("Server and setup", (
            "serve", "start", "install-scripts", "scripts-path", "relaunch",
            "update", "easyeda-extension",
        )),
        ("Features and dependencies", (
            "features", "install-deps",
        )),
        ("Diagnostics", (
            "doctor", "health", "perf", "compute-status",
        )),
        ("Browser UIs", (
            "dashboard", "stop-dashboard", "vote",
        )),
        ("Altium SDK reach", (
            "sdk-coverage", "sdk-probe", "sdk-symbols",
        )),
        ("Owner profiles", (
            "profile-init", "profile-list", "profile-show", "profile-use",
            "profile-validate", "profile-new-project",
            "phases-show", "phases-enable", "phases-disable",
            "router-show", "router-use",
        )),
        ("Design modes", (
            "mode-list", "mode-show", "mode-use", "mode-init",
        )),
        ("Offline analysis (no running Altium)", (
            "review", "bom", "netlist",
        )),
        ("Engineering calculators", (
            "calc", *cli.CALC_COMMANDS, "calc-cross-check",
        )),
        ("Fab capabilities and materials", (
            "stackup-vendors", "stackup-show", "stackup-profile",
            "laminates", "fab-list", "fab-rules", "fab-compare", "fab-refresh",
        )),
        ("IPC standards", (
            "std-list", "std-rules", "std-floors",
        )),
        ("Part documents", (
            "part-fetch-docs", "ul",
        )),
        ("Skills and rules", (
            "skills",
        )),
        ("Backups", (
            "edit-backup",
        )),
        ("Altium 365", (
            "altium365-login", "altium365-logout",
            "altium365-scan-library", "altium365-update-library",
            "altium365-scan-where-used",
        )),
        ("Experimental", (
            "eco-execute",
        )),
    ]


class GroupedCommandHelp(argparse.HelpFormatter):
    """Print the command list in sections instead of one flat run.

    The only hook argparse gives is the pseudo-action list its
    subparsers action carries, so this intercepts that one action and
    lays its entries out under headings. Everything else -- options, the
    usage line, each subcommand's own --help -- formats exactly as
    argparse would.

    A command in no group still prints, under "Other". Dropping it would
    hide a command from the only listing anyone reads, and silently
    hiding it is worse than listing it in the wrong place.
    """

    def __init__(self, prog, groups=(), **kwargs):
        super().__init__(prog, **kwargs)
        self._groups = list(groups)

    def _format_action(self, action):
        if not self._groups or not isinstance(
                action, argparse._SubParsersAction):
            return super()._format_action(action)
        left = {entry.dest: entry for entry in action._get_subactions()}
        sections = []
        for title, names in self._groups:
            listed = [left.pop(name) for name in names if name in left]
            if listed:
                sections.append((title, listed))
        if left:
            sections.append(("Other", list(left.values())))
        out = []
        for title, listed in sections:
            out.append("%*s%s:\n" % (self._current_indent, "", title))
            self._indent()
            for entry in listed:
                out.append(super()._format_action(entry))
            self._dedent()
            out.append("\n")
        return "".join(out)


def build_parser() -> argparse.ArgumentParser:
    """Every CLI command, in one place, so a test can enumerate them.

    Split out of main() for exactly that: command_groups() names the
    commands it lays out, and without a parser to ask, nothing could
    check that the two still agree.
    """
    # Lazy import, but earlier than the parser needs it: the calculator
    # subcommands are GENERATED from cli.CALC_COMMANDS, so the table has
    # to exist before the parser is built. Still cheap -- cli pulls in
    # os/shutil/sys/pathlib only, and everything heavier in it is
    # imported inside the function that needs it, so the no-argument MCP
    # stdio path is unaffected.
    from . import cli

    parser = argparse.ArgumentParser(
        prog="eda-agent",
        description=(
            "MCP server bridge for Altium Designer. "
            "Run with no arguments to start the MCP server on stdio."
        ),
        # partial, because argparse builds the formatter itself and
        # calls it with prog= only. The groups have to ride along.
        formatter_class=functools.partial(
            GroupedCommandHelp, groups=command_groups()),
    )
    # The bug-report template and CONTRIBUTING both ask reporters for
    # `eda-agent --version`. Without this the flag was an argparse error,
    # so the first thing a bug reporter was told to run did not work.
    from . import __version__ as _pkg_version
    parser.add_argument(
        "--version", action="version",
        version=f"eda-agent {_pkg_version}",
    )
    # Top-level flag so `eda-agent --no-dashboard` works without the
    # `serve` subcommand. Important: most MCP clients invoke the binary
    # with NO arguments, so this needs to attach at the top level.
    parser.add_argument(
        "--no-dashboard", action="store_true",
        help=("Skip the in-process web dashboard. Required by strict "
              "MCP stdio clients (Codex, etc) that can't tolerate the "
              "dashboard thread's side-effects. Equivalent to setting "
              "EDA_AGENT_DISABLE_DASHBOARD=1 / EDA_AGENT_HEADLESS=1."),
    )
    parser.add_argument(
        "--headless", action="store_true",
        help="Alias for --no-dashboard.",
    )
    # Top-level so `eda-agent --backend kicad` works with no subcommand, the
    # way MCP clients invoke the binary. The real selection happens at import
    # from EDA_AGENT_BACKEND; when this flag names a different backend we
    # re-exec with that env set so registration runs against the right one.
    parser.add_argument(
        # Choices come from BACKENDS rather than a literal list: adding a
        # backend to the registry and forgetting this line rejects the new
        # name here while EDA_AGENT_BACKEND accepts it, so the flag and the
        # variable disagree about what exists. That is how 'easyeda' was
        # unreachable from the CLI after the backend itself worked.
        "--backend", choices=BACKENDS, default=None,
        help=("Which EDA tool to drive (default: altium). Selects the tool "
              "surface: 'altium' is the full Altium suite, 'kicad' the "
              "KiCad-native tools, 'easyeda' the EasyEDA Pro tools, 'both' "
              "the union of Altium and KiCad. Equivalent to setting "
              "EDA_AGENT_BACKEND."),
    )
    parser.add_argument(
        # Read per call, not at import, so unlike --backend it needs no
        # re-exec: setting the variable before anything runs is enough.
        "--compute", choices=("python", "rust", "auto"), default=None,
        help=("Which implementation runs the CPU-heavy loops (default: "
              "python). 'rust' uses the optional eda-agent-compute wheel "
              "and refuses to start without it; 'auto' uses it when "
              "installed. Same results either way. Equivalent to setting "
              "EDA_AGENT_COMPUTE. See docs/RUST_COMPUTE.md."),
    )
    parser.add_argument(
        "--toolset", choices=TOOLSETS, default=None,
        help=("How many tools to advertise (default: full). 'minimal' "
              "exposes only tool_catalog and tool_invoke, keeping every "
              "other tool reachable through them, for MCP clients that "
              "limit tool count or are slow to load hundreds of schemas. "
              "Equivalent to setting EDA_AGENT_TOOLSET."),
    )
    parser.add_argument(
        # For one run, without touching the profile. The profile is where
        # this belongs when it is the owner's standing answer; this is for
        # trying a gate on, and for a client that has an env block and no
        # profile directory of its own.
        "--phases", default=None, metavar="STAGES",
        help=("Which NPI stages to run, comma-separated: feasibility, "
              "research, prototype, evt, dvt, pvt, or 'all'. Default: none, which "
              "leaves the three design_phase_* tools unadvertised. 'none' "
              "turns the gate off over a profile that turned it on. "
              "Equivalent to setting EDA_AGENT_PHASES."),
    )
    parser.add_argument(
        # For one run. Unlike --phases this needs no reload: a mode does
        # not change which tools exist, only what design_session_start
        # picks when a run names no mode.
        "--mode", default=None, metavar="MODE",
        help=("The design mode a run uses when it names none: full_design, "
              "schematic_only, layout_only, reference_redraw, "
              "devkit_derivative, reusable_block, or one from the "
              "profile's modes/. "
              "Equivalent to setting EDA_AGENT_MODE; see mode-list."),
    )
    # title= puts the commands in their own section rather than under
    # argparse's "positional arguments", which is what they are but not
    # what anyone is scanning the help for.
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND",
                                       title="commands")

    # serve -- default when no args given
    serve_p = subparsers.add_parser(
        "serve",
        help="Run the MCP server on stdio (default when no args given)",
    )
    serve_p.add_argument(
        "--no-dashboard", action="store_true",
        help="Skip the in-process web dashboard (see top-level flag).",
    )
    serve_p.add_argument(
        "--headless", action="store_true",
        help="Alias for --no-dashboard.",
    )
    serve_p.add_argument(
        "--backend", choices=BACKENDS, default=None,
        help="Which EDA tool to drive (see top-level flag).",
    )

    # scripts-path
    subparsers.add_parser(
        "scripts-path",
        help="Print the path to the bundled DelphiScript files",
    )

    # install-scripts
    install_p = subparsers.add_parser(
        "install-scripts",
        help="Copy bundled scripts to a directory of your choice",
    )
    install_p.add_argument(
        "--dest",
        help=r"Destination directory (default: the folder Altium's Global Projects list loads it from, else %%USERPROFILE%%\EDA Agent\scripts)",
    )
    install_p.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing scripts without prompting",
    )

    # easyeda-extension -- where the editor half is, and building it
    ext_p = subparsers.add_parser(
        "easyeda-extension",
        help=("Print where the EasyEDA extension source is (path), or "
              "build the .eext to import into EasyEDA Pro (build; needs "
              "Node.js)."),
    )
    ext_p.add_argument("action", choices=["path", "build"])
    ext_p.add_argument(
        "--out", default=None, metavar="DIR",
        help=("Folder to build in. An installed copy is built beside the "
              "default workspace unless this is given; a checkout builds "
              "in place."),
    )

    # relaunch -- start the bridge script in the running Altium, on request
    relaunch_p = subparsers.add_parser(
        "relaunch",
        help=("Ask the running Altium to run StartMCPServer from the "
              "installed script project. Leaves pending requests alone and "
              "does nothing if the bridge already answers."),
    )
    relaunch_p.add_argument("--prjscr", default=None, metavar="PATH",
                            help="Script project to run (default: the "
                                 "install-scripts destination).")
    relaunch_p.add_argument("--dry-run", action="store_true",
                            help="Print the command instead of running it.")
    relaunch_p.add_argument("--force", action="store_true",
                            help="Run it even when the bridge answers a ping.")
    relaunch_p.add_argument("--restart", action="store_true",
                            help="Stop the running loop after its current "
                                 "command and start it again (after "
                                 "install-scripts). Other sessions' calls "
                                 "wait through it instead of failing.")

    # update -- pull a newer eda-agent into this clone, after asking
    # health -- offline, fast
    subparsers.add_parser(
        "health",
        help="Fast offline preconditions (workspace, pointer file, scripts)",
    )


    # doctor -- full preflight, talks to Altium
    doctor_p = subparsers.add_parser(
        "doctor",
        help="Full preflight: workspace + Altium + version + canary IPC calls",
    )
    doctor_p.add_argument(
        "--library",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "Optional .SchLib path to test reachability. Repeat for "
            "multiple libs. The doctor never crawls; it only tests "
            "paths you supply."
        ),
    )
    doctor_p.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of the text report.",
    )

    # features -- what is installed, what each feature offers and needs
    feat_p = subparsers.add_parser(
        "features",
        help="List features and dependencies: installed, missing, versions",
    )
    feat_p.add_argument("--deep", action="store_true",
                        help="Also run the slow checks (openEMS import, versions of programs).")
    feat_p.add_argument("--json", action="store_true", help="Machine-readable output.")
    feat_p.add_argument("--on", metavar="FEATURE", default="",
                        help="Switch a switchable feature (an engine) on.")
    feat_p.add_argument("--off", metavar="FEATURE", default="",
                        help="Switch a switchable feature (an engine) off.")
    feat_p.add_argument("--set-path", metavar="VARIABLE=PATH", default="",
                        help="Save where a program is, e.g. "
                             "EDA_AGENT_OPENEMS_DIR=F:\\openEMS; used by every later "
                             "session unless the environment sets it.")
    feat_p.add_argument("--clear-path", metavar="VARIABLE", default="",
                        help="Forget a saved program location.")

    # install-deps -- one command that installs what features need
    inst_p = subparsers.add_parser(
        "install-deps",
        help="Install what features need (all of them with --all)",
        epilog=("Python packages go into this Python with pip, one call per "
                "feature; the Rust wheels are built from this checkout when "
                "cargo is present; GPL engines get their own environment. "
                "Programs such as openEMS and LTspice cannot be installed "
                "this way: their steps are printed. `eda-agent features` "
                "lists the feature names."),
    )
    inst_p.add_argument("names", nargs="*", metavar="FEATURE",
                        help="Features to install (see `eda-agent features`).")
    inst_p.add_argument("--all", action="store_true", dest="everything",
                        help="Every feature except the development ones.")
    inst_p.add_argument("--dev", action="store_true",
                        help="With --all, include the test suite and website tools.")
    inst_p.add_argument("--dry-run", action="store_true",
                        help="Show the plan and change nothing.")
    inst_p.add_argument("--yes", "-y", action="store_true",
                        help="Do not ask before installing.")
    inst_p.add_argument("--json", action="store_true", help="Machine-readable output.")

    # compute-status -- which A* implementation would run, and why
    subparsers.add_parser(
        "compute-status",
        help="Show whether the Rust compute wheel is installed and in use",
    )

    # eco-execute -- EXPERIMENTAL, UNVERIFIED: auto-press the ECO dialog
    # The full story lives in the epilog rather than in `help`: a
    # paragraph here is reprinted in the top-level command list and
    # swamps every other entry.
    eco_p = subparsers.add_parser(
        "eco-execute",
        help="EXPERIMENTAL. Auto-press Altium's ECO dialog (needs --confirm).",
        epilog=(
            "EXPERIMENTAL, UNVERIFIED. Watches for Altium's Engineering "
            "Change Order dialog and presses Validate Changes / Execute "
            "Changes / Close on it automatically, via app_drive_dialogs' "
            "existing reactive driver. Off unless --confirm is passed. "
            "This automates the one step eda-agent's own guidance and "
            "proj_sync_pcb's docstring say needs a human; see "
            "docs/ENGINEERING_TOOLS.md before using it on a real design. "
            "Trigger the ECO separately (proj_sync_pcb via your MCP "
            "client, or Design > Update PCB Document in Altium itself) "
            "while this is running -- it only watches and presses, it "
            "does not trigger anything."
        ),
    )
    eco_p.add_argument(
        "--confirm", action="store_true",
        help="Required. Acknowledges this presses Execute Changes without "
             "a human looking at the dialog first.",
    )
    eco_p.add_argument(
        "--validate-only", action="store_true",
        help="Press Validate Changes only; leave Execute Changes/Close "
             "for a human to press after reviewing the preview.",
    )
    eco_p.add_argument(
        "--allow-confirm-dialogs", action="store_true",
        help="Also answer yes/no confirmation dialogs encountered along "
             "the way (see app_drive_dialogs' allow_confirm).",
    )
    eco_p.add_argument(
        "--wait-first", type=float, default=60.0,
        help="Seconds to wait for the ECO dialog to appear (default 60).",
    )
    eco_p.add_argument(
        "--budget", type=float, default=300.0,
        help="Seconds before giving up on a wedged dialog sequence (default 300).",
    )

    # perf -- where the time went, from logs already on disk
    perf_p = subparsers.add_parser(
        "perf",
        help="Report where call time goes, from the workspace's own logs.",
    )
    perf_p.add_argument("--json", action="store_true", dest="json_out",
                        help="Emit machine-readable JSON instead of the table.")
    perf_p.add_argument("--limit", type=int, default=15,
                        help="How many commands to list (default 15).")

    # sdk-coverage -- the generic property layer against Altium's own
    # declarations. Needs reference/altium_sdk.json, which
    # scripts/altium_sdk_reflect.ps1 produces from the local install.
    sdk_p = subparsers.add_parser(
        "sdk-coverage",
        help="Report how much of Altium's SDK the property chains reach.",
    )
    sdk_p.add_argument("--json", action="store_true", dest="json_out",
                       help="Emit machine-readable JSON instead of the table.")
    sdk_p.add_argument("--detail", type=int, default=0, metavar="N",
                       help="List N missing property names per object type.")
    sdk_p.add_argument("--sdk-json", default=None, metavar="PATH",
                       help="Read a reflected SDK from PATH instead of "
                            "reference/altium_sdk.json.")

    # sdk-probe -- what sdk-coverage cannot know. The assembly says a
    # property is declared; only the running engine says whether it is
    # reachable, and finding out costs a fault that stops the loop, so
    # this is a deliberate command and never part of a tool call.
    probe_p = subparsers.add_parser(
        "sdk-probe",
        help="Ask the running Altium which declared properties it exposes.",
    )
    probe_p.add_argument("--object-type", default="component",
                         metavar="KIND", dest="object_type",
                         help="Schematic object kind to probe: component, "
                              "pin, port, netlabel, wire, sheetsymbol, ... "
                              "(default: component).")
    probe_p.add_argument("--designator", default="", metavar="REF",
                         help="Component to read (default: the first on the "
                              "active sheet). Components only; every other "
                              "kind is picked with --index.")
    probe_p.add_argument("--index", type=int, default=0, metavar="N",
                         help="Which object of that kind on the sheet, from "
                              "0. For the kinds that have no designator.")
    probe_p.add_argument("--properties", default="", metavar="A,B,C",
                         help="Probe only these names. Default: every "
                              "candidate the generator plans for.")
    probe_p.add_argument("--doc-path", default="", metavar="PATH",
                         help="Schematic to read instead of the active one.")
    probe_p.add_argument("--json", action="store_true", dest="json_out",
                         help="Emit machine-readable JSON instead of a table.")
    probe_p.add_argument("--sdk-json", default=None, metavar="PATH",
                         help="Read a reflected SDK from PATH instead of "
                              "reference/altium_sdk.json.")

    # sdk-symbols -- the offline half of sdk-probe. The scripting engine's library
    # carries the engine's registered names, and a name it does not carry
    # halts the debugger when a script touches it, so this is what the
    # generator checks before emitting a line.
    sym_p = subparsers.add_parser(
        "sdk-symbols",
        help="Report what the scripting engine will resolve, offline.",
    )
    sym_p.add_argument("--refresh", action="store_true",
                       help="Re-extract the table from the local install.")
    sym_p.add_argument("--name", default="", metavar="NAME",
                       help="Explain how one member can be reached.")
    sym_p.add_argument("--json", action="store_true", dest="json_out",
                       help="Emit machine-readable JSON instead of the table.")
    sym_p.add_argument("--sdk-json", default=None, metavar="PATH",
                       help="Read a reflected SDK from PATH instead of "
                            "reference/altium_sdk.json.")

    # profile-* -- per-workspace owner profile (naming/rules/fab/footprint
    # conventions, document units & grid, project templates). See profile.py
    # and docs/PROFILES.md. Flat hyphenated verbs, same style as
    # scripts-path/install-scripts and altium365-login/altium365-logout -- this
    # codebase has no nested-subcommand precedent to follow instead.
    profile_init_p = subparsers.add_parser(
        "profile-init",
        help="Scaffold a new owner profile (see docs/PROFILES.md).",
    )
    profile_init_p.add_argument("name", help="Profile name.")
    profile_init_p.add_argument(
        "--here", action="store_true",
        help="Scaffold a project-local .eda-agent/profile/ in the current "
             "directory instead of a centrally-switchable one. Meant to be "
             "committed to that project's own repo.",
    )

    subparsers.add_parser("profile-list", help="List central profiles and which one is active.")

    profile_show_p = subparsers.add_parser(
        "profile-show",
        help="Show the profile actually in effect for the current directory.",
    )
    profile_show_p.add_argument("--json", action="store_true", dest="json_out",
                                help="Emit machine-readable JSON.")

    profile_use_p = subparsers.add_parser(
        "profile-use",
        help="Set the centrally active profile.",
    )
    profile_use_p.add_argument("name")

    profile_validate_p = subparsers.add_parser(
        "profile-validate",
        help="Load every file in a profile and report errors.",
    )
    profile_validate_p.add_argument("name", nargs="?", default=None,
                                    help="Central profile name (default: whatever resolves here).")
    profile_validate_p.add_argument("--here", action="store_true",
                                    help="Validate the project-local .eda-agent/profile/ in cwd.")

    profile_new_project_p = subparsers.add_parser(
        "profile-new-project",
        help="Copy a profile's templates/<name>/ tree to a new project directory.",
    )
    profile_new_project_p.add_argument("template")
    profile_new_project_p.add_argument("dest")
    profile_new_project_p.add_argument(
        "--force", action="store_true",
        help="Copy into a non-empty destination. Files the template also "
             "has are overwritten; anything else already there is left "
             "alone (this merges, it does not replace the directory).")

    # The NPI gate. Off by default, and recorded in the profile beside the
    # owner's other house rules, because which stages a programme runs is
    # one of those rather than a property of the board in front of you.
    phases_show_p = subparsers.add_parser(
        "phases-show",
        help="Which NPI stages are in force (EVT, DVT, PVT and the rest), "
             "and which setting decided it.",
    )
    phases_show_p.add_argument("--json", action="store_true", dest="json_out",
                               help="Emit machine-readable JSON.")

    phases_enable_p = subparsers.add_parser(
        "phases-enable",
        help="Run the named NPI stages, or all five when none are named. "
             "Writes the active profile's phase_gates.json.",
    )
    phases_enable_p.add_argument(
        "stages", nargs="*", metavar="STAGE",
        help="feasibility, research, prototype, evt, dvt, pvt (also 'design "
             "validation' and the other spellings). None means all six. "
             "They always run in that order, whatever order you name them.")

    subparsers.add_parser(
        "phases-disable",
        help="Stop running NPI stages. Answers already recorded are kept "
             "and come back if the stages do.",
    )

    # router-* -- which autorouter engine routing runs use (route/engine.py)
    router_show_p = subparsers.add_parser(
        "router-show",
        help="Which autorouter engine routing runs use (default or euan), "
             "and which setting decided it.",
    )
    router_show_p.add_argument("--json", action="store_true", dest="json_out",
                               help="Emit machine-readable JSON.")
    router_use_p = subparsers.add_parser(
        "router-use",
        help="Choose the autorouter engine: 'default', or 'euan' for the "
             "alternative router from Euan's fork (off by default). Writes "
             "the active profile's router.json.",
    )
    router_use_p.add_argument("engine", choices=("default", "euan"),  # = engine.ENGINES
                              help="default (the usual router) or euan.")

    # mode-* -- design modes: presets for the kind of run (design/modes.py)
    subparsers.add_parser("mode-list", help="List the design modes and which is selected.")
    mode_show_p = subparsers.add_parser(
        "mode-show", help="Show one design mode in full (default: the selected one).")
    mode_show_p.add_argument("name", nargs="?", default=None)
    mode_show_p.add_argument("--json", action="store_true", dest="json_out",
                             help="Emit machine-readable JSON.")
    mode_use_p = subparsers.add_parser(
        "mode-use", help="Select the design mode runs use when they name none.")
    mode_use_p.add_argument("name", nargs="?", default=None)
    mode_use_p.add_argument("--clear", action="store_true",
                            help="Forget the selection (back to full_design).")
    mode_init_p = subparsers.add_parser(
        "mode-init", help="Scaffold a design mode in the active profile's modes/.")
    mode_init_p.add_argument("name")
    mode_init_p.add_argument("--extends", default=None, metavar="MODE",
                             help="Base it on this mode, e.g. reference_redraw.")
    mode_init_p.add_argument("--force", action="store_true",
                             help="Replace an existing file.")

    # dashboard -- local web UI for the MCP bridge
    update_p = subparsers.add_parser(
        "update",
        help=("Update from your remote or a local folder, and say "
              "what is left to do"),
        epilog=(
            "Checks four things that go stale independently: your git remote, the\n"
            "installed package, the deployed DelphiScript files, and the copy Altium\n"
            "has COMPILED. Redeploys the scripts when they differ.\n"
            "\n"
            "Only the remote you PUSH to is checked. Other remotes are opt-in, because\n"
            "a checkout can have your fork, the project it came from and a colleague's\n"
            "copy configured at once:\n"
            "\n"
            "    eda-agent update --from upstream\n"
            "\n"
            "--from <folder> updates from a local copy, with no git and no network in\n"
            "it: another checkout, a copy on a share, a release directory. It reads\n"
            "that folder's version and SCRIPT_VERSION and deploys its Altium scripts.\n"
            "\n"
            "    eda-agent update --from D:\\builds\\eda-agent-0.7.1\n"
            "\n"
            "It will NOT pull (that touches your tree; pass --pull, and it is refused\n"
            "on a dirty tree), it will NOT pip install for you, and it CANNOT reload\n"
            "Altium's script project because there is no API for it, so that step is\n"
            "reported for you to do.\n"
            "\n"
            "Exits 0 when current, 1 when something needs you, 2 on an error.\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    update_p.add_argument(
        "--pull", action="store_true",
        help="Also run `git pull --ff-only`. Refused on a dirty tree.")
    update_p.add_argument(
        "--fetch", action="store_true",
        help="Refresh remote refs first, so 'behind by N' is current "
             "rather than from your last fetch.")
    update_p.add_argument(
        "--check", dest="check_only", action="store_true",
        help="Report only; change nothing.")
    update_p.add_argument(
        "--force-scripts", action="store_true",
        help="Redeploy the Altium scripts even when the versions match.")
    update_p.add_argument(
        "--from", dest="source", metavar="FOLDER|REMOTE", default="",
        help="Update from a local eda-agent folder (a checkout, a copy "
             "on a share, a release directory), or compare against "
             "another git remote by name. A path that exists is "
             "treated as a folder.")
    update_p.add_argument(
        "--yes", action="store_true",
        help=("Apply the update instead of only reporting: fast-forward "
              "this clone, reinstall if the dependencies changed, copy the "
              "scripts and restart the Altium loop."))
    update_p.add_argument(
        "--no-relaunch", action="store_true",
        help="With --yes, leave the Altium loop running the old scripts.")
    update_p.add_argument(
        "--json", dest="json_out", action="store_true",
        help="Print the steps as JSON.")

    # --- calculators -------------------------------------------------
    # Generated from cli.CALC_COMMANDS so a flag cannot drift from the
    # parameter it fills. Ten hand-written blocks would be ten chances
    # for that, and argparse reports the mismatch as a TypeError at the
    # moment the user runs the command.
    for _verb, (_fn, _help, _params) in cli.CALC_COMMANDS.items():
        _p = subparsers.add_parser(
            _verb, help=_help,
            epilog=("Every calculator reports a `status`: exact (a "
                    "definition), published (a named standard or "
                    "textbook closed form) or estimate (a rule of "
                    "thumb). Use --json for the full reply."))
        for _name, _type, _default, _phelp in _params:
            if _default is None:
                _p.add_argument(f"--{_name.replace('_', '-')}",
                                dest=_name, type=_type, required=True,
                                help=_phelp)
            else:
                _p.add_argument(f"--{_name.replace('_', '-')}",
                                dest=_name, type=_type, default=_default,
                                help=f"{_phelp} (default: {_default})")
        _p.add_argument("--json", dest="json_out", action="store_true",
                        help="Print the full reply as JSON.")

    cross_p = subparsers.add_parser(
        "calc-cross-check",
        help="Compare a calculator against a locally built pcb-toolkit",
        epilog=("pcb-toolkit is OPTIONAL and is not published as a "
                "binary, so it must be built from source with Rust. "
                "Nothing in eda-agent needs it; it is a second opinion. "
                "Exits 1 when the two disagree."),
    )
    cross_p.add_argument("calculator",
                         help="Function name in engineering.pcb_calc, "
                              "e.g. ipc2221_spacing")
    cross_p.add_argument("--arg", action="append", metavar="NAME=VALUE",
                         help="Argument to pass to both. Repeatable.")
    cross_p.add_argument("--json", dest="json_out", action="store_true",
                         help="Print the full comparison as JSON.")

    # --- fab capabilities, stackups, laminates -----------------------
    subparsers.add_parser(
        "stackup-vendors",
        help="List the bundled fab vendors, with source and age",
    ).add_argument("--json", dest="json_out", action="store_true",
                   help="Print as JSON.")
    stackup_show_p = subparsers.add_parser(
        "stackup-show",
        help="Show one vendor's capabilities and stackup templates",
    )
    stackup_show_p.add_argument("vendor", help="e.g. jlcpcb, pcbway")
    stackup_show_p.add_argument("--json", dest="json_out",
                                action="store_true", help="Print as JSON.")
    stackup_profile_p = subparsers.add_parser(
        "stackup-profile",
        help="Emit a fab profile JSON for a bundled vendor",
        epilog=("Refuses when the vendor does not publish every minimum a "
                "fab profile needs, and names them. Nothing here will "
                "guess a design rule. Supply the missing ones with "
                "--fill min_hole_to_hole_mils=17.7 once the fab has told "
                "you; they are recorded as yours, not theirs."),
    )
    stackup_profile_p.add_argument("vendor", help="e.g. jlcpcb, pcbway")
    stackup_profile_p.add_argument(
        "--fill", action="append", metavar="NAME=MILS",
        help="Supply a minimum the vendor does not publish. Repeatable.")
    subparsers.add_parser(
        "laminates",
        help="Bundled laminate properties, with BOTH dielectric constants",
    ).add_argument("--json", dest="json_out", action="store_true",
                   help="Print as JSON.")

    skills_p = subparsers.add_parser(
        "skills",
        help="List skills, query their structured rules, validate and render them",
        epilog=("Generic skills come from this checkout's skills folder; with "
                "--workspace, that workspace's .eda-agent/skills are added and "
                "a client rule replaces a generic rule with the same id."),
    )
    skills_p.add_argument("action", choices=("list", "rules", "check", "render",
                                             "categories", "stop-check",
                                             "install-hooks", "gate-status"),
                          help="list: skills and their metadata; rules: query "
                               "rules; check: validate; render: write RULES.md "
                               "from rules.yaml; categories: the vocabulary; stop-check: the "
                               "Claude Code Stop hook (reads its JSON on stdin); "
                               "install-hooks: add that hook to the workspace's "
                               ".claude/settings.json; gate-status: what is "
                               "edited and not verified.")
    skills_p.add_argument("--workspace", default="",
                          help="Design workspace whose client skills are added.")
    skills_p.add_argument("--category", default="", help="Only this category.")
    skills_p.add_argument("--applies-to", dest="applies_to", default="",
                          help="Only rules for this object (symbol, footprint, ...).")
    skills_p.add_argument("--severity", default="",
                          help="must, should or info (should includes must).")
    skills_p.add_argument("--tag", default="", help="Only rules with this tag.")
    skills_p.add_argument("--backend", choices=BACKENDS, default="",
                          help="Only rules for this backend.")
    skills_p.add_argument("--text", default="", help="Substring search in rules.")
    skills_p.add_argument("--json", dest="json_out", action="store_true",
                          help="Print as JSON.")

    eb_p = subparsers.add_parser(
        "edit-backup",
        help="Keep copies of unsaved library edits (Altium Auto Save and "
             "edit cache) outside Altium",
        epilog=("Copies files only; never opens a document or talks to "
                "Altium. Unsaved edits reach disk only through Altium's Auto "
                "Save (Preferences > Data Management > Backup), never through "
                "a local save of a server item. Settings: "
                "~/.eda-agent/edit_backup.json."),
    )
    eb_p.add_argument("action", choices=("status", "run", "watch", "list",
                                         "restore", "config"),
                      help="status: settings, folders, last pass; run: one pass; "
                           "watch: a pass every interval until stopped; list: "
                           "the copies (MATCH filters); restore: copy BACKUP out "
                           "to a folder of its own; config: change settings.")
    eb_p.add_argument("target", nargs="?", default="",
                      help="list: text to match (item, name, file); "
                           "restore: the backup file.")
    eb_p.add_argument("--dir", dest="eb_dir", default=None,
                      help="config: the backup folder ('' clears it).")
    eb_p.add_argument("--enable", dest="eb_enabled", action="store_const",
                      const=True, default=None,
                      help="config: start the watcher with every eda-agent server.")
    eb_p.add_argument("--disable", dest="eb_enabled", action="store_const",
                      const=False, help="config: do not start it.")
    eb_p.add_argument("--interval", dest="eb_interval", type=float, default=None,
                      help="config: minutes between passes.")
    eb_p.add_argument("--keep", dest="eb_keep", type=int, default=None,
                      help="config: copies kept per file (beyond --keep-days).")
    eb_p.add_argument("--keep-days", dest="eb_keep_days", type=int, default=None,
                      help="config: days a copy is kept at least.")
    eb_p.add_argument("--add-autosave-dir", dest="eb_add_dirs", action="append",
                      default=None, help="config: another Auto Save folder to watch.")
    eb_p.add_argument("--to", dest="eb_to", default="",
                      help="restore: destination folder.")
    eb_p.add_argument("--json", dest="json_out", action="store_true",
                      help="Print as JSON.")

    docs_p = subparsers.add_parser(
        "part-fetch-docs",
        help="Download a part's datasheet, package drawing, app notes and "
             "STEP model from its manufacturer",
        epilog=("Plain HTTP first; a site that refuses it (HTTP 429, a "
                "JavaScript check) is read by a real Edge or Chrome window "
                "placed off screen, with no dialog and nothing written to "
                "Downloads. A captcha or sign-in is never answered. Files "
                "go under <workspace>/.eda/datasheets and .eda/models."),
    )
    docs_p.add_argument("mpn", help="Manufacturer part number, e.g. QPA9903")
    docs_p.add_argument("--manufacturer", default="",
                        help="Manufacturer name, when the MPN alone is ambiguous.")
    docs_p.add_argument("--workspace", default="",
                        help="Design workspace (its .eda folder is used). "
                             "Default: EDA_AGENT_DOCS_ROOT, else the nearest "
                             ".eda folder above the current directory.")
    docs_p.add_argument("--kinds", default="",
                        help="Comma-separated: datasheet,package,appnote,model3d "
                             "(default all).")
    docs_p.add_argument("--product-url", default="",
                        help="The manufacturer's product page, when known.")
    docs_p.add_argument("--refresh", action="store_true",
                        help="Fetch again even when the cache holds the files.")
    docs_p.add_argument("--browser", choices=("auto", "always", "never"),
                        default="auto", help="When to use a real browser.")
    docs_p.add_argument("--browser-mode", choices=("offscreen", "visible", "headless"),
                        default="offscreen", help="How the browser window is shown.")
    docs_p.add_argument("--json", dest="json_out", action="store_true",
                        help="Print the full result as JSON.")

    ul_p = subparsers.add_parser(
        "ul",
        help="Open a part on Ultra Librarian in your browser and file the "
             "Altium + STEP ZIP you download",
        epilog=("Ultra Librarian's terms forbid automated access, so the "
                "download is your click. This opens the search in your own "
                "browser, waits for the ZIP in Downloads, checks it and "
                "unpacks it to <workspace>/.eda/models/<MPN>/ultralibrarian/."),
    )
    ul_p.add_argument("mpn", help="Manufacturer part number, e.g. LM5085")
    ul_p.add_argument("--workspace", default="",
                      help="Design workspace (its .eda folder is used).")
    ul_p.add_argument("--pickup", action="store_true",
                      help="Only file a ZIP already downloaded; open nothing.")
    ul_p.add_argument("--no-open", dest="no_open", action="store_true",
                      help="Do not open the browser; just wait for the ZIP.")
    ul_p.add_argument("--wait", dest="ul_wait", type=float, default=300.0,
                      help="Seconds to wait for the download (default 300).")
    ul_p.add_argument("--zip", dest="ul_zip", default="",
                      help="File this ZIP instead of searching Downloads.")
    ul_p.add_argument("--downloads", dest="ul_downloads", default="",
                      help="Folder to search instead of Downloads.")
    ul_p.add_argument("--json", dest="json_out", action="store_true",
                      help="Print the result as JSON.")

    std_list_p = subparsers.add_parser(
        "std-list",
        help="The IPC standards catalogue: current revisions and scope",
    )
    std_list_p.add_argument("--domain", choices=("design", "fabrication",
                            "materials", "assembly", "data"),
                            help="Only standards of this domain.")
    std_list_p.add_argument("--priority", type=int, choices=(1, 2, 3),
                            help="Only this priority (1 drives rules now).")
    std_list_p.add_argument("--json", dest="json_out", action="store_true",
                            help="Print as JSON.")
    std_rules_p = subparsers.add_parser(
        "std-rules",
        help="IPC rule definitions and which have values in the profile",
        epilog=("Values come from your licensed copy, in the active "
                "profile's standards/values.json; the repository ships none. "
                "See docs/IPC_STANDARDS.md."),
    )
    std_rules_p.add_argument("--category",
                             help="Only rules of this category, e.g. annular_ring.")
    std_rules_p.add_argument("--json", dest="json_out", action="store_true",
                             help="Print as JSON.")
    subparsers.add_parser(
        "std-floors",
        help="Write the IPC class floors the fab rules read, from profile values",
    ).add_argument("--json", dest="json_out", action="store_true",
                   help="Print as JSON.")

    subparsers.add_parser(
        "fab-list",
        help="Fab connectors: which fabs have design-rule data, and its age",
    ).add_argument("--json", dest="json_out", action="store_true",
                   help="Print as JSON.")
    fab_rules_p = subparsers.add_parser(
        "fab-rules",
        help="Every published design rule of one fab build, with quotes",
        epilog=("A rule the fab does not publish is listed as missing with "
                "the reason; nothing is guessed. --ipc-class reads the "
                "class floors from the active profile's "
                "standards/ipc_class_floors.json and is refused without it."),
    )
    fab_rules_p.add_argument("vendor", help="e.g. jlcpcb, technoservice")
    fab_rules_p.add_argument("--layers", type=int, required=True,
                             help="Copper layer count.")
    fab_rules_p.add_argument("--oz", type=float, default=1.0,
                             help="Outer copper weight in oz (default 1).")
    fab_rules_p.add_argument("--tier", default="standard",
                             help="The fab's tier or process (fab-list shows them).")
    fab_rules_p.add_argument("--ipc-class", type=int, choices=(1, 2, 3),
                             help="Also apply IPC class floors.")
    fab_rules_p.add_argument("--json", dest="json_out", action="store_true",
                             help="Print as JSON.")
    fab_cmp_p = subparsers.add_parser(
        "fab-compare",
        help="All fabs and tiers side by side for one build",
    )
    fab_cmp_p.add_argument("--layers", type=int, required=True,
                           help="Copper layer count.")
    fab_cmp_p.add_argument("--oz", type=float, default=1.0,
                           help="Outer copper weight in oz (default 1).")
    fab_cmp_p.add_argument("--key", action="append", dest="keys",
                           help="Rule key to show, e.g. min_track. Repeatable.")
    fab_cmp_p.add_argument("--json", dest="json_out", action="store_true",
                           help="Print as JSON.")
    fab_ref_p = subparsers.add_parser(
        "fab-refresh",
        help="Re-read a fab's pages and check every stored quote",
        epilog=("Obeys robots.txt. For a site that refuses, save the page "
                "from a browser and pass it with --file. Snapshots go to "
                "%%USERPROFILE%%/.eda-agent/fab_snapshots/. Never rewrites "
                "a figure; --write only moves the reading date, and only "
                "when every quote was found again."),
    )
    fab_ref_p.add_argument("vendor", help="Connector key (fab-list).")
    fab_ref_p.add_argument("--file", action="append", dest="files",
                           help="A saved copy of a page. Repeatable.")
    fab_ref_p.add_argument("--write", action="store_true",
                           help="Move the reading date when all quotes match.")
    fab_ref_p.add_argument("--json", dest="json_out", action="store_true",
                           help="Print as JSON.")

    dash_p = subparsers.add_parser(
        "dashboard",
        help="Launch the local web dashboard (http://127.0.0.1:8766).",
        epilog=(
            "Shows live MCP activity, performance and health. The "
            "in-Altium status form has an 'Open Dashboard' button that "
            "auto-launches this server's URL via a workspace sentinel."
        ),
    )
    dash_p.add_argument("--host", default="127.0.0.1",
                        choices=("127.0.0.1", "localhost", "::1"),
                        help="A loopback address; the dashboard is never "
                             "served to another machine.")
    dash_p.add_argument("--port", type=int, default=8766)
    dash_p.add_argument("--debug", action="store_true")

    # start -- bring one design workspace up from its .eda-agent/workspace.json
    start_p = subparsers.add_parser(
        "start",
        help=("Bring a design workspace up: its profile, dashboard, doctor and "
              "Altium 365 login, from <workspace>/.eda-agent/workspace.json."),
        epilog=("Make the file once with --init, run from the workspace folder: "
                "eda-agent start --init --profile NAME --port 8777 "
                "--altium365-workspace https://<name>.365.altium.com/. "
                "Secrets stay in your user environment, never in the file."),
    )
    start_p.add_argument("--workspace", default="",
                         help="Workspace folder (default: found from the current one).")
    start_p.add_argument("--init", action="store_true",
                         help="Write or update the workspace's settings file and stop.")
    start_p.add_argument("--profile", default="", help="Central profile to activate.")
    start_p.add_argument("--port", type=int, default=0, help="Dashboard port.")
    start_p.add_argument("--altium365-workspace", action="append", default=[],
                         dest="altium365_workspace", metavar="URL",
                         help="Altium 365 workspace the tools may use. Repeatable.")
    start_p.add_argument("--no-dashboard", action="store_true")
    start_p.add_argument("--no-doctor", action="store_true")
    start_p.add_argument("--no-login", action="store_true")
    start_p.add_argument("--relogin", action="store_true",
                         help="Sign in to Nexar again even if the saved login is valid.")
    start_p.add_argument("--shortcut", action="store_true",
                         help="Make a desktop shortcut that runs start for this workspace.")

    # altium365-login -- sign in to Nexar once for the Altium 365 tools
    subparsers.add_parser(
        "altium365-login",
        help=("Sign in to Nexar in the browser for the altium365_ tools "
              "(needs EDA_AGENT_NEXAR_APP_ID, plus EDA_AGENT_NEXAR_CLIENT_SECRET for a "
              "Nexar portal app). The workspace route needs no "
              "sign-in: set EDA_AGENT_ALTIUM365_DOMAIN and EDA_AGENT_ALTIUM365_TOKEN."),
    )
    subparsers.add_parser(
        "altium365-logout",
        help="Forget the saved Nexar login of altium365-login.",
    )
    for verb, what in (("altium365-scan-library",
                        "Read a workspace's whole managed library into the active "
                        "profile (library/<host>/), continuing an unfinished scan."),
                       ("altium365-update-library",
                        "Refresh a scanned library: reread all but its bulk block, and "
                        "say whether a full scan is needed."),
                       ("altium365-scan-where-used",
                        "Read which managed parts every project and release of a "
                        "workspace uses, for altium365_where_used; continues an "
                        "unfinished scan, then rereads only what changed.")):
        lib_p = subparsers.add_parser(verb, help=what)
        lib_p.add_argument("--workspace", default="",
                           help="Workspace URL (default: the profile's one).")
        lib_p.add_argument("--database-dir", default="",
                           help="Keep the database here instead of in the profile.")
        if verb == "altium365-scan-library":
            lib_p.add_argument("--workers", type=int, default=4,
                               help="Readers on different row ranges at once (1-16).")
            lib_p.add_argument("--restart", action="store_true",
                               help="Drop an unfinished scan and start over.")
        elif verb == "altium365-scan-where-used":
            lib_p.add_argument("--workers", type=int, default=4,
                               help="Projects read at once (1-8).")
            lib_p.add_argument("--max-age-hours", type=float, default=24.0,
                               help="Read a project again when older than this.")

    # stop-dashboard -- terminate the dashboard process by PID file
    stop_dash_p = subparsers.add_parser(
        "stop-dashboard",
        help="Stop the dashboard process (reads workspace/dashboard.pid).",
        epilog=("Use this when the dashboard was launched detached by the "
                "Altium script and you want to kill it without rebooting."),
    )

    # vote -- pairwise-preference vote UI in the browser
    vote_p = subparsers.add_parser(
        "vote",
        help="Launch the pairwise layout-preference vote UI in a browser.",
        epilog=(
            "Generates two layouts of the same plan; you click the "
            "better one. Builds training data for the quality model."
        ),
    )
    vote_p.add_argument("--plan", required=True, type=Path,
                        help="Path to the DesignPlan JSON to vote on.")
    vote_p.add_argument("--symbols", type=Path, default=None,
                        help="Symbol fixtures JSON for offline mode. "
                             "Omit to use the live Altium bridge.")
    vote_p.add_argument("--host", default="127.0.0.1")
    vote_p.add_argument("--port", type=int, default=8765)
    vote_p.add_argument("--debug", action="store_true")

    # review -- OFFLINE FALLBACK, opt-in schematic review (no Altium).
    # Not the preferred path: the live-Altium tools see connectivity this
    # reader can't. Disabled unless --offline / EDA_AGENT_HEADLESS_REVIEW=1.
    review_p = subparsers.add_parser(
        "review",
        help="Offline fallback design review of a .SchDoc/.PrjPcb (needs --offline).",
        epilog=(
            "Parses the file directly (without a running Altium) for "
            "the component-level subset only: missing MPN / datasheet, "
            "placeholder values, designator collisions. NOT the preferred "
            "path -- prefer the live tools when Altium is available. Opt-in: "
            "requires --offline (or EDA_AGENT_HEADLESS_REVIEW=1)."
        ),
    )
    review_p.add_argument("file", type=Path,
                          help="Path to a .SchDoc sheet or a .PrjPcb project "
                               "(reviews all its sheets).")
    review_p.add_argument("--offline", action="store_true",
                          help="Opt in to the no-Altium file-reader review. "
                               "Required (this review is off by default); the "
                               "live-Altium tools are preferred when a session "
                               "is available.")
    review_p.add_argument("--json", action="store_true",
                          help="Emit the full report as JSON.")
    review_p.add_argument("--sarif", action="store_true",
                          help="Emit SARIF 2.1.0 (for GitHub code scanning / "
                               "PR annotations).")
    review_p.add_argument("--fail-on", dest="fail_on", default="error",
                          choices=["error", "warning", "info", "never"],
                          help="Exit non-zero when a finding at or above this "
                               "severity exists (default: error).")

    # bom -- offline consolidated BOM (opt-in, no Altium).
    bom_p = subparsers.add_parser(
        "bom",
        help=("Offline consolidated BOM from a .SchDoc/.PrjPcb (no running "
              "Altium). Opt-in: requires --offline (or "
              "EDA_AGENT_HEADLESS_REVIEW=1). Prefer live proj_get_bom."))
    bom_p.add_argument("file", type=Path, help="A .SchDoc or .PrjPcb.")
    bom_p.add_argument("--offline", action="store_true",
                       help="Opt in to the no-Altium reader (required).")
    bom_p.add_argument("--csv", action="store_true", help="Emit CSV.")
    bom_p.add_argument("--json", action="store_true", help="Emit JSON.")

    # netlist -- offline geometric netlist + connectivity ERC (opt-in).
    net_p = subparsers.add_parser(
        "netlist",
        help=("Offline netlist reconstruction + connectivity ERC "
              "(single_pin_net, net_short) from a .SchDoc (no running "
              "Altium). Opt-in: requires --offline. Prefer live "
              "proj_get_nets/proj_run_erc."))
    net_p.add_argument("file", type=Path, help="A .SchDoc sheet.")
    net_p.add_argument("--offline", action="store_true",
                       help="Opt in to the no-Altium solver (required).")
    net_p.add_argument("--json", action="store_true", help="Emit JSON.")
    net_p.add_argument("--sarif", action="store_true",
                       help="Emit SARIF 2.1.0 (GitHub code scanning / PR "
                            "annotations).")
    net_p.add_argument("--fail-on", dest="fail_on", default="error",
                       choices=["error", "warning", "info", "never"],
                       help="Exit non-zero on a finding at/above this "
                            "severity (default: error).")

    # calc -- the offline engineering calculators, without an MCP client.
    calc_p = subparsers.add_parser(
        "calc",
        help=("Run an engineering calculator by name: `eda-agent calc "
              "fusing-current width_mils=10`. Bare `eda-agent calc` "
              "lists them with the inputs each one takes."),
    )
    calc_p.add_argument("name", nargs="?", help="Calculator name.")
    calc_p.add_argument("inputs", nargs="*", metavar="KEY=VALUE",
                        help="Inputs, named as the calculator's arguments.")
    calc_p.add_argument("--json", action="store_true", help="Emit JSON.")

    return parser


def main() -> int:
    """CLI entry point.

    Subcommands:
      serve             -- run the MCP server (default when no args given)
      scripts-path      -- print the path to the bundled DelphiScript files
      install-scripts   -- copy bundled scripts to a chosen directory
      easyeda-extension -- locate or build the EasyEDA extension
      relaunch          -- start the bridge script in the running Altium

    IMPORTANT: when invoked with no arguments, this MUST start the MCP
    server on stdio -- MCP-compatible clients rely on that behaviour.
    """
    # build_parser() imports this too; the dispatch below needs it in
    # its own scope. Both are the same cached module object.
    from . import cli

    parser = build_parser()
    args = parser.parse_args()

    # Resolve the active profile (see profile.py) before anything else runs,
    # so naming.py / ipc7351.py's own EDA_AGENT_IPC_DIR reads transparently
    # pick up a profile's naming.json / company_goals.json. Safe at any point
    # before the first tool call: registration (just above, at import) only
    # decides WHICH tools exist, not what they read at call time.
    from . import profile as _profile
    _profile.apply_env()

    # Backend was already registered at import from EDA_AGENT_BACKEND. If
    # --backend asks for a different one, re-exec once with the env set so the
    # reload registers the right tool surface. MCP clients pass the backend via
    # env, not this flag, so their startup never re-execs. A sentinel prevents
    # an exec loop if the child somehow disagrees.
    # --toolset needs the same treatment for the same reason: the surface
    # is chosen at import, so changing it after parsing is too late.
    # --phases likewise: whether the three phase tools exist is decided
    # while design.py is registering, which has already happened here.
    if getattr(args, "mode", None):
        os.environ["EDA_AGENT_MODE"] = args.mode.strip()
    # --compute before anything can run a search, and checked here: a
    # server asked for Rust that cannot load it should say so at start,
    # not on the first routing call an hour later.
    requested_compute = getattr(args, "compute", None)
    if requested_compute:
        os.environ["EDA_AGENT_COMPUTE"] = requested_compute
    # Program locations saved on the Features page and the switches that
    # set a variable (the Rust kernels): defaults under whatever the
    # environment says, so every command and the server see them.
    from .features import state as _feature_state
    _feature_state.apply()
    if args.command == "features":
        return cli.cmd_features(deep=args.deep, as_json=args.json,
                                on=args.on, off=args.off,
                                set_path=args.set_path, clear_path=args.clear_path)
    if args.command == "install-deps":
        return cli.cmd_install_deps(args.names, everything=args.everything,
                                    dev=args.dev, dry_run=args.dry_run,
                                    assume_yes=args.yes, as_json=args.json)
    if args.command == "compute-status":
        from . import compute as _compute
        st = _compute.status()
        for k, v in st.items():
            print(f"{k}: {v}")
        return 1 if "error" in st else 0
    if args.command in (None, "serve"):
        from . import compute as _compute
        st = _compute.status()
        if "error" in st:
            print(f"compute: {st['error']}", file=sys.stderr)
            return 2

    requested = getattr(args, "backend", None)
    requested_toolset = getattr(args, "toolset", None)
    requested_phases = getattr(args, "phases", None)
    needs_backend = bool(requested) and requested != ACTIVE_BACKEND
    needs_toolset = (bool(requested_toolset)
                     and requested_toolset != ACTIVE_TOOLSET)
    needs_phases = False
    if requested_phases is not None:
        from .design.phase_gates import parse_stages as _parse_stages
        try:
            wanted = _parse_stages(requested_phases)
        except ValueError as exc:
            print(f"--phases: {exc}", file=sys.stderr)
            return 2
        # Compared parsed, not as typed: "evt,dvt" and "dvt evt" ask for
        # the same thing and neither should reload over the other. Read
        # before the variable is set, or it would be comparing the
        # request against itself.
        in_force = _profile.get_phase_stages()
        # "none" has to survive as itself: an empty value means "the
        # profile decides", which is the opposite of what was asked.
        os.environ["EDA_AGENT_PHASES"] = requested_phases.strip() or "none"
        # Only serving needs the reload. The tool surface is chosen at
        # import, so the line above is too late for it; every other
        # command reads the setting when it runs and is already correct.
        #
        # And re-execing for them would cost them their output: os.execv
        # on Windows does not replace this process, it starts a detached
        # one and exits, so `--phases evt phases-show` printed nothing at
        # all and returned 0.
        needs_phases = args.command in (None, "serve") and wanted != in_force
    if ((needs_backend or needs_toolset or needs_phases)
            and not os.environ.get("_EDA_AGENT_BACKEND_REEXEC")):
        if needs_backend:
            os.environ["EDA_AGENT_BACKEND"] = requested
        if needs_toolset:
            os.environ["EDA_AGENT_TOOLSET"] = requested_toolset
        # EDA_AGENT_PHASES is already set above, for the commands that
        # need it without a reload.
        os.environ["_EDA_AGENT_BACKEND_REEXEC"] = "1"
        return _start_again([sys.executable, "-m", "eda_agent.server",
                             *sys.argv[1:]])

    if (args.command is None or args.command == "serve") \
            and os.environ.get("EDA_AGENT_RELOAD") == "1":
        # Development: a proxy runs the server as a child and restarts it
        # when the source changes, so the client never reconnects.
        from . import early
        from .devproxy import main as reload_main
        return reload_main(sys.argv[1:], stdin=early.state.stdin)

    if args.command is None or args.command == "serve":
        # Honour the flag whether it was given at the top level
        # (`eda-agent --no-dashboard`) or on the serve subcommand
        # (`eda-agent serve --no-dashboard`). Either form should work.
        no_dash = bool(
            getattr(args, "no_dashboard", False)
            or getattr(args, "headless", False)
        )
        return serve_mcp(no_dashboard=no_dash)

    if args.command == "scripts-path":
        return cli.cmd_scripts_path()
    if args.command == "install-scripts":
        return cli.cmd_install_scripts(dest=args.dest, force=args.force)
    if args.command == "easyeda-extension":
        return cli.cmd_easyeda_extension(args.action, out=args.out)
    if args.command == "relaunch":
        return cli.cmd_relaunch(prjscr=args.prjscr, dry_run=args.dry_run,
                                force=args.force, restart=args.restart)
    if args.command == "dashboard":
        from .web.dashboard import main as dashboard_main
        return dashboard_main([
            "--host", args.host,
            "--port", str(args.port),
            *(["--debug"] if args.debug else []),
        ])
    if args.command == "start":
        from .workspace_start import cmd_start
        return cmd_start(args)
    if args.command == "stop-dashboard":
        # Read the PID written by the dashboard process and SIGTERM it.
        # No PID file = no dashboard running -> success (idempotent stop).
        import os as _os, signal as _sig
        pid_path = get_config().workspace_dir / "dashboard.pid"
        if not pid_path.exists():
            print("dashboard.pid not found -- dashboard not running "
                  "(or workspace mismatch).")
            return 0
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError) as e:
            print(f"could not read dashboard.pid: {e}")
            return 1
        try:
            if sys.platform == "win32":
                # On Windows, SIGTERM isn't honoured for native procs;
                # use TerminateProcess via taskkill for reliability.
                import subprocess as _sp
                from .noconsole import no_window
                _sp.run(["taskkill", "/PID", str(pid), "/F"],
                        capture_output=True, check=False, **no_window())
            else:
                _os.kill(pid, _sig.SIGTERM)
            print(f"stopped dashboard pid {pid}")
            try: pid_path.unlink()
            except OSError: pass
            return 0
        except Exception as e:
            print(f"could not stop dashboard pid {pid}: {e}")
            return 1
    if args.command == "altium365-login":
        import webbrowser
        from .altium365 import (Altium365Error, Altium365Session, browser_login,
                                login_workspaces, read_environment)
        try:
            config = read_environment()
            print(browser_login(config, webbrowser.open))
            for line in login_workspaces(Altium365Session(config)):
                print(line)
            return 0
        except Altium365Error as exc:
            print(f"Not signed in: {exc}")
            return 1
    if args.command == "altium365-logout":
        from .altium365 import forget_login, read_environment
        path = read_environment().saved_login
        try:
            gone = forget_login(path)
        except OSError as exc:
            print(f"Could not remove {path}: {exc}")
            return 1
        print(f"Signed out: removed {path}." if gone else "No saved Nexar login.")
        return 0
    if args.command in ("altium365-scan-library", "altium365-update-library",
                        "altium365-scan-where-used"):
        from .altium365 import Altium365Error, Altium365Session
        from .altium365_library import resolve_target, scan_library, update_library
        from .altium365_where_used import scan_where_used
        try:
            url, db = resolve_target(args.workspace, args.database_dir)
            print(f"{url} -> {db}", flush=True)
            say = lambda m: print(m, flush=True)  # noqa: E731
            if args.command == "altium365-scan-library":
                done = scan_library(Altium365Session(), url, db, workers=args.workers,
                                    restart=args.restart, progress=say)
            elif args.command == "altium365-scan-where-used":
                done = scan_where_used(Altium365Session(), url, db, workers=args.workers,
                                       max_seconds=None, max_age_hours=args.max_age_hours,
                                       progress=say)
            else:
                done = update_library(Altium365Session(), url, db, progress=say)
        except Altium365Error as exc:
            print(f"Stopped: {exc}")
            return 1
        import json as _json
        print(_json.dumps(done, indent=1, ensure_ascii=False))
        return 0
    if args.command == "calc":
        return cli.cmd_calc_by_name(args.name, args.inputs,
                                    as_json=args.json)
    if args.command in ("health", "doctor"):
        from .diag.checks import format_report, overall_exit_code
        if args.command == "health":
            from .diag.health import run_health_checks
            checks = run_health_checks()
            title = "eda-agent health"
        else:
            from .diag.doctor import run_doctor_checks
            checks = run_doctor_checks(library_paths=args.library)
            title = "eda-agent doctor"

        emit_json = bool(getattr(args, "json", False))
        if emit_json:
            import json as _json
            payload = {
                "title": title,
                "checks": [
                    {
                        "name": c.name,
                        "status": c.status.value,
                        "message": c.message,
                        "fix": c.fix,
                        "severity": c.severity.value,
                    }
                    for c in checks
                ],
            }
            print(_json.dumps(payload, indent=2))
        else:
            print(format_report(checks, title=title))
        return overall_exit_code(checks)

    if args.command == "eco-execute":
        return cli.cmd_eco_execute(
            confirm=args.confirm,
            validate_only=args.validate_only,
            allow_confirm_dialogs=args.allow_confirm_dialogs,
            wait_first=args.wait_first,
            budget=args.budget,
        )

    if args.command == "perf":
        return cli.cmd_perf(as_json=args.json_out, limit=args.limit)
    if args.command == "sdk-coverage":
        return cli.cmd_sdk_coverage(as_json=args.json_out,
                                    detail=args.detail,
                                    sdk_json=args.sdk_json)
    if args.command == "sdk-probe":
        return cli.cmd_sdk_probe(designator=args.designator,
                                 object_type=args.object_type,
                                 index=args.index,
                                 properties=args.properties,
                                 doc_path=args.doc_path,
                                 as_json=args.json_out,
                                 sdk_json=args.sdk_json)
    if args.command == "sdk-symbols":
        return cli.cmd_sdk_symbols(refresh=args.refresh, name=args.name,
                                   as_json=args.json_out,
                                   sdk_json=args.sdk_json)
    if args.command == "profile-init":
        return cli.cmd_profile_init(args.name, here=args.here)
    if args.command == "profile-list":
        return cli.cmd_profile_list()
    if args.command == "profile-show":
        return cli.cmd_profile_show(as_json=args.json_out)
    if args.command == "profile-use":
        return cli.cmd_profile_use(args.name)
    if args.command == "profile-validate":
        return cli.cmd_profile_validate(name=args.name, here=args.here)
    if args.command == "profile-new-project":
        return cli.cmd_profile_new_project(args.template, args.dest, force=args.force)
    if args.command == "mode-list":
        return cli.cmd_mode_list()
    if args.command == "mode-show":
        return cli.cmd_mode_show(args.name, as_json=args.json_out)
    if args.command == "mode-use":
        return cli.cmd_mode_use(args.name, clear=args.clear)
    if args.command == "mode-init":
        return cli.cmd_mode_init(args.name, extends=args.extends, force=args.force)
    if args.command == "phases-show":
        return cli.cmd_phases_show(as_json=args.json_out)
    if args.command == "phases-enable":
        return cli.cmd_phases_enable(args.stages)
    if args.command == "phases-disable":
        return cli.cmd_phases_disable()
    if args.command == "router-show":
        return cli.cmd_router_show(as_json=args.json_out)
    if args.command == "router-use":
        return cli.cmd_router_use(args.engine)

    if args.command == "update":
        # --yes is the APPLY half (fast-forward, reinstall, copy scripts,
        # restart the loop). Without it the verb REPORTS what is stale
        # across remote, package, deployed scripts and the compiled copy.
        if getattr(args, "yes", False):
            return cli.cmd_update_apply(
                check_only=args.check_only, assume_yes=True,
                relaunch=not args.no_relaunch)
        return cli.cmd_update(pull=args.pull, fetch=args.fetch,
                              check_only=args.check_only,
                              force_scripts=args.force_scripts,
                              source=args.source, as_json=args.json_out)
    if args.command == "calc-cross-check":
        return cli.cmd_calc_cross_check(args.calculator, args.arg,
                                        as_json=args.json_out)
    if args.command == "stackup-vendors":
        return cli.cmd_stackup_vendors(as_json=args.json_out)
    if args.command == "stackup-show":
        return cli.cmd_stackup_show(args.vendor, as_json=args.json_out)
    if args.command == "stackup-profile":
        return cli.cmd_stackup_profile(args.vendor, fill=args.fill)
    if args.command == "laminates":
        return cli.cmd_laminates(as_json=args.json_out)
    if args.command == "skills":
        return cli.cmd_skills(
            args.action, workspace=args.workspace, category=args.category,
            applies_to=args.applies_to, severity=args.severity, tag=args.tag,
            backend=args.backend, text=args.text, as_json=args.json_out)
    if args.command == "edit-backup":
        return cli.cmd_edit_backup(
            args.action, args.target, directory=args.eb_dir,
            enabled=args.eb_enabled, interval=args.eb_interval,
            keep=args.eb_keep, keep_days=args.eb_keep_days,
            add_dirs=args.eb_add_dirs, to=args.eb_to, as_json=args.json_out)
    if args.command == "part-fetch-docs":
        return cli.cmd_part_fetch_docs(
            args.mpn, manufacturer=args.manufacturer, workspace=args.workspace,
            kinds=args.kinds, product_url=args.product_url, refresh=args.refresh,
            browser=args.browser, browser_mode=args.browser_mode,
            as_json=args.json_out)
    if args.command == "ul":
        return cli.cmd_part_ul(
            args.mpn, workspace=args.workspace, pickup=args.pickup,
            no_open=args.no_open, wait_s=args.ul_wait, zip_path=args.ul_zip,
            downloads=args.ul_downloads, as_json=args.json_out)
    if args.command == "std-list":
        return cli.cmd_std_list(domain=args.domain, priority=args.priority,
                                as_json=args.json_out)
    if args.command == "std-rules":
        return cli.cmd_std_rules(category=args.category, as_json=args.json_out)
    if args.command == "std-floors":
        return cli.cmd_std_floors(as_json=args.json_out)
    if args.command == "fab-list":
        return cli.cmd_fab_list(as_json=args.json_out)
    if args.command == "fab-rules":
        return cli.cmd_fab_rules(args.vendor, layers=args.layers, oz=args.oz,
                                 tier=args.tier, ipc_class=args.ipc_class,
                                 as_json=args.json_out)
    if args.command == "fab-compare":
        return cli.cmd_fab_compare(layers=args.layers, oz=args.oz,
                                   keys=args.keys, as_json=args.json_out)
    if args.command == "fab-refresh":
        return cli.cmd_fab_refresh(args.vendor, files=args.files,
                                   write=args.write, as_json=args.json_out)

    if args.command in cli.CALC_COMMANDS:
        _, _, params = cli.CALC_COMMANDS[args.command]
        return cli.cmd_calc(
            args.command,
            {name: getattr(args, name) for name, _t, _d, _h in params},
            as_json=args.json_out)

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
