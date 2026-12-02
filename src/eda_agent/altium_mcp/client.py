# SPDX-License-Identifier: Apache-2.0
"""Talk to Altium's MCP connectors as an MCP client.

One live session per connector and event loop, owned by a background
task: the bridge executable starts once, initialises once, and later
calls reuse it, which is what keeps a native read from costing a process
start each time. The owner closes the session after
``EDA_AGENT_ALTIUM_MCP_IDLE_S`` seconds without a request and opens a new
one on the next; a session that dies is replaced the same way. Requests
are served one at a time, which is how Altium answers them anyway.

Everything here returns plain dicts. A failure to reach Altium is
``{"ok": False, "reason": ...}`` with the reason Altium or the transport
gave, never an exception through the tool layer.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, Optional

from .discover import Connector

__all__ = ["NativeError", "call_tool", "list_tools", "shutdown", "timeout_s"]

ENV_TIMEOUT = "EDA_AGENT_ALTIUM_MCP_TIMEOUT_S"
ENV_IDLE = "EDA_AGENT_ALTIUM_MCP_IDLE_S"
_CONNECT_TIMEOUT_S = 30.0
#: Tool lists are cached this long per connector; Altium only changes
#: them when the extension updates or Experimental Tools is switched.
_TOOLS_TTL_S = 300.0


class NativeError(RuntimeError):
    """Altium's MCP server could not be reached or did not answer."""


def _float_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


def timeout_s() -> float:
    return _float_env(ENV_TIMEOUT, 120.0)


def _errlog():
    stream = sys.stderr
    if stream is None or getattr(stream, "closed", False):
        return open(os.devnull, "w", encoding="utf-8")
    return stream


async def _open(stack: AsyncExitStack, conn: Connector):
    """Enter the transport and an initialised ClientSession."""
    from mcp import ClientSession
    if conn.transport == "http":
        try:
            from mcp.client.streamable_http import streamablehttp_client
        except ImportError:  # mcp before 1.8: SSE only
            streamablehttp_client = None
        if streamablehttp_client is not None:
            streams = await stack.enter_async_context(
                streamablehttp_client(conn.url, headers=conn.headers or None))
        else:
            from mcp.client.sse import sse_client
            streams = await stack.enter_async_context(
                sse_client(conn.url, headers=conn.headers or None))
        read, write = streams[0], streams[1]
    else:
        from mcp.client.stdio import StdioServerParameters, get_default_environment, stdio_client
        env = get_default_environment()
        env.update(conn.env)
        params = StdioServerParameters(command=conn.command, args=list(conn.args),
                                       env=env)
        read, write = await stack.enter_async_context(
            stdio_client(params, errlog=_errlog()))
    session = await stack.enter_async_context(ClientSession(read, write))
    init = await session.initialize()
    return session, init


class _Live:
    """The owner task and request queue of one connector's session."""

    def __init__(self, conn: Connector):
        self.conn = conn
        self.queue: asyncio.Queue = asyncio.Queue()
        self.ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self.server_info: dict[str, Any] = {}
        self.task = asyncio.create_task(self._own(), name=f"altium-mcp:{conn.name}")

    @property
    def alive(self) -> bool:
        return not self.task.done()

    async def _own(self) -> None:
        from mcp.shared.exceptions import McpError
        idle = _float_env(ENV_IDLE, 600.0)
        try:
            async with AsyncExitStack() as stack:
                try:
                    # asyncio.timeout, not wait_for: the transports enter anyio
                    # cancel scopes that must be left by the task that entered
                    # them, and wait_for runs its coroutine as another task on
                    # Python 3.11.
                    async with asyncio.timeout(_CONNECT_TIMEOUT_S):
                        session, init = await _open(stack, self.conn)
                except BaseException as exc:
                    if not self.ready.done():
                        self.ready.set_exception(NativeError(_reason(exc)))
                    raise
                info = getattr(init, "serverInfo", None)
                self.server_info = {
                    "name": getattr(info, "name", ""),
                    "version": getattr(info, "version", ""),
                    "protocol": getattr(init, "protocolVersion", ""),
                    "instructions": getattr(init, "instructions", None) or "",
                }
                self.ready.set_result(True)
                while True:
                    try:
                        job = await asyncio.wait_for(self.queue.get(), idle)
                    except asyncio.TimeoutError:
                        return
                    if job is None:
                        return
                    kind, payload, fut = job
                    if fut.cancelled():
                        continue
                    try:
                        if kind == "list":
                            out = await session.list_tools()
                        else:
                            name, args = payload
                            out = await session.call_tool(name, args)
                    except McpError as exc:
                        # An error answer (bad arguments, unknown tool): the
                        # session itself is fine and stays open.
                        if not fut.done():
                            fut.set_exception(NativeError(_reason(exc)))
                        continue
                    except BaseException as exc:  # the session is suspect now
                        if not fut.done():
                            fut.set_exception(NativeError(_reason(exc)))
                        raise
                    if not fut.done():
                        fut.set_result(out)
        except asyncio.CancelledError:
            raise
        except BaseException:
            # The failure already reached the request that met it.
            pass
        finally:
            # Anything still queued gets an answer rather than a hang.
            while not self.queue.empty():
                job = self.queue.get_nowait()
                if job and not job[2].done():
                    job[2].set_exception(NativeError("the session to Altium closed"))

    async def request(self, kind: str, payload: Any, timeout: float):
        await asyncio.wait_for(asyncio.shield(self.ready), _CONNECT_TIMEOUT_S + 5)
        fut = asyncio.get_running_loop().create_future()
        await self.queue.put((kind, payload, fut))
        return await asyncio.wait_for(fut, timeout)


#: (loop id, connector key) -> live session.
_LIVE: dict[tuple, _Live] = {}
#: connector key -> (time, tools)
_TOOLS: dict[tuple, tuple[float, list[dict[str, Any]]]] = {}


def _reason(exc: BaseException) -> str:
    if isinstance(exc, asyncio.TimeoutError):
        return "Altium's MCP server did not answer in time"
    if isinstance(exc, FileNotFoundError):
        return f"the connector's program was not found: {exc}"
    if isinstance(exc, BaseExceptionGroup):  # anyio task groups wrap failures
        inner = [e for e in exc.exceptions]
        if inner:
            return _reason(inner[0])
    text = str(exc) or type(exc).__name__
    return text


def _live(conn: Connector) -> _Live:
    loop = asyncio.get_running_loop()
    key = (id(loop), conn.key)
    live = _LIVE.get(key)
    if live is None or not live.alive:
        live = _Live(conn)
        _LIVE[key] = live
    return live


async def _request(conn: Connector, kind: str, payload: Any, timeout: float):
    live = _live(conn)
    try:
        return await live.request(kind, payload, timeout), live
    except NativeError:
        raise
    except asyncio.TimeoutError as exc:
        raise NativeError(_reason(exc)) from exc


def _tool_dict(tool: Any) -> dict[str, Any]:
    ann = getattr(tool, "annotations", None)
    if ann is not None and hasattr(ann, "model_dump"):
        ann = ann.model_dump(exclude_none=True)
    return {"name": tool.name,
            "description": getattr(tool, "description", "") or "",
            "input_schema": getattr(tool, "inputSchema", None) or {},
            "annotations": ann or {}}


async def list_tools(conn: Connector, refresh: bool = False) -> dict[str, Any]:
    """The connector's tools, cached for a few minutes."""
    now = time.monotonic()
    cached = _TOOLS.get(conn.key)
    if cached and not refresh and now - cached[0] < _TOOLS_TTL_S:
        return {"ok": True, "tools": cached[1], "cached": True}
    try:
        out, live = await _request(conn, "list", None, timeout_s())
    except NativeError as exc:
        return {"ok": False, "reason": str(exc)}
    tools = [_tool_dict(t) for t in getattr(out, "tools", [])]
    _TOOLS[conn.key] = (now, tools)
    return {"ok": True, "tools": tools, "cached": False, "server": live.server_info}


def _shots_dir() -> Path:
    path = Path(tempfile.gettempdir()) / "eda-agent" / "altium-mcp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _content(item: Any, tool: str) -> Any:
    """One result block as something a dict can carry."""
    kind = getattr(item, "type", "")
    if kind == "text":
        text = item.text
        stripped = text.lstrip()
        if stripped[:1] in "{[":
            try:
                return json.loads(text)
            except ValueError:
                pass
        return text
    if kind == "image":
        ext = {"image/png": ".png", "image/jpeg": ".jpg"}.get(item.mimeType, ".bin")
        path = _shots_dir() / f"{tool}-{int(time.time() * 1000)}{ext}"
        path.write_bytes(base64.b64decode(item.data))
        return {"image": str(path), "mime_type": item.mimeType}
    if kind == "resource":
        res = item.resource
        return {"resource": str(getattr(res, "uri", "")),
                "text": getattr(res, "text", None)}
    if kind == "resource_link":
        return {"resource": str(getattr(item, "uri", "")),
                "name": getattr(item, "name", "")}
    return {"unsupported_content": kind}


async def call_tool(conn: Connector, name: str,
                    arguments: Optional[dict[str, Any]] = None,
                    timeout: Optional[float] = None) -> dict[str, Any]:
    """Run one native tool; Altium's error text comes back as the reason."""
    try:
        out, _ = await _request(conn, "call", (name, dict(arguments or {})),
                                timeout or timeout_s())
    except NativeError as exc:
        return {"ok": False, "reason": str(exc)}
    raw = getattr(out, "content", None) or []
    blocks = [_content(c, name) for c in raw]
    result: dict[str, Any] = {"ok": not bool(getattr(out, "isError", False))}
    structured = getattr(out, "structuredContent", None)
    # Structured content is the better answer for data, but a picture is
    # taken from its content block (saved to a file) so no base64 reaches
    # the model.
    only_text = all(getattr(c, "type", "") == "text" for c in raw)
    if structured is not None and only_text:
        result["result"] = structured
    elif len(blocks) == 1:
        result["result"] = blocks[0]
    else:
        result["result"] = blocks
    if not result["ok"]:
        text = blocks[0] if blocks and isinstance(blocks[0], str) else ""
        result["reason"] = text or "Altium's MCP server reported an error"
    return result


async def shutdown() -> None:
    """Close every session this loop owns (tests, server exit)."""
    loop_id = id(asyncio.get_running_loop())
    for key in [k for k in _LIVE if k[0] == loop_id]:
        live = _LIVE.pop(key)
        if live.alive:
            await live.queue.put(None)
            try:
                await asyncio.wait_for(live.task, 10)
            except (asyncio.TimeoutError, Exception):
                live.task.cancel()
