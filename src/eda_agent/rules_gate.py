# SPDX-License-Identifier: Apache-2.0
r"""Always-on rule gate for library work.

Rules written down are no use if a session never reads them, and that has
happened too often. So the server enforces three things, whatever the client:

1. Loaded before editing. The first call of a tool that changes a library
   object (symbol, footprint, 3D model, managed item) is refused unless the
   rules for that kind of object were loaded in the last ``TTL_S`` seconds.
   The refusal itself carries the rules (generic plus the workspace's own),
   which marks them loaded, so the next call goes through with the rules
   already in the agent's context. ``lib_get_rules`` loads them up front.
   The rules expire so a long session, whose early context may have been
   compacted away, gets them again.

2. Planned before creating. A tool that makes a new library item is refused
   until the library was asked about it (``lib_plan_part``, or
   ``lib_plan_batch`` / ``altium365_match_bom`` for a list) in the last
   ``TTL_S`` seconds. That call finds the part that exists already, or the
   closest one to copy from; made after the item, it only finds the
   duplicate. It needs no scanned library to count: with none it says so.

3. Verified before handing over. Every gated edit marks its object kind
   as "edited, not verified" in ``<workspace>/.eda/rules-gate.json``. A
   verification tool clears it (``mark_verified``). The Claude Code Stop
   hook, ``eda-agent skills stop-check``, refuses to end the turn while
   anything is edited and unverified, and says which rules to check.

There is no switch for people. ``EDA_AGENT_RULE_GATE=off`` exists only for
the test suite, which drives library tools against stubs.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .atomicfile import replace_with_retry

TTL_S = 2 * 60 * 60
_ENV_OFF = "EDA_AGENT_RULE_GATE"

#: Verbs (second token of a lib_ tool) that change something.
_WRITE_VERBS = {
    "add", "create", "set", "delete", "move", "rename", "copy", "rotate",
    "fix", "convert", "link", "remove", "normalize", "split", "update",
    "redraw", "batch", "write", "generate", "auto", "clear", "save",
    "restore", "finish",
}
#: lib_ tools that read only although their verb sounds like a write.
_READ_ONLY = {"lib_set_active_part", "lib_set_current_component",
              "lib_set_current_footprint", "lib_backup_library",
              "lib_save_footprint_library"}

_A365_WRITES = re.compile(
    r"^altium365_(create|publish|release|set|update)_")
_OBJ_WRITES = {"obj_create", "obj_modify", "obj_delete", "obj_batch_create",
               "obj_batch_modify", "obj_batch_delete", "obj_copy"}

#: What asks the library about a part before it is made.
PLANNERS = frozenset({"lib_plan_part", "lib_plan_batch", "altium365_match_bom"})
#: What makes a new symbol, footprint or managed item.
_NEW_ITEM = frozenset({
    "lib_create_symbol", "lib_create_ic_symbol", "lib_create_passive_symbol",
    "lib_create_symbol_in_parts", "lib_create_footprint",
    "lib_create_footprint_from_package", "lib_create_standard_footprint",
    "lib_generate_ipc_batch", "altium365_create_draft_from_file",
    "altium365_publish_library_file"})
_PLAN = "(plan)"
_PLAN_FIRST = (
    "PLAN_FIRST: {tool} makes a new library item, and the library has not been asked "
    "about it in this session. Nothing was made. Call lib_plan_part with the MPN "
    "(lib_plan_batch for a list): it says whether the part exists already, and if not, "
    "which part to copy from and which folder, name and description to use.")

_lock = threading.Lock()
_loaded: dict[str, float] = {}


def enabled() -> bool:
    return os.environ.get(_ENV_OFF, "").strip().lower() not in ("off", "0", "false")


def object_kind(tool: str, arguments: Optional[dict] = None) -> Optional[str]:
    """The applies_to kind a tool call edits, or None when it edits no
    library object (reads, boards, schematics)."""
    if _A365_WRITES.match(tool):
        return "a365-item"
    if tool.startswith("lib_"):
        if tool in _READ_ONLY:
            return None
        parts = tool.split("_")
        if len(parts) < 2 or parts[1] not in _WRITE_VERBS:
            return None
        if re.search(r"3d|model|bod(y|ies)", tool):
            return "model3d"
        if re.search(r"footprint|pad|via|mech|designator|ipc|height|label|"
                     r"electrode|assembly", tool):
            return "footprint"
        if re.search(r"symbol|pin|part|alias|ic_|passive", tool):
            return "symbol"
        return "component"
    if tool in _OBJ_WRITES:
        blob = json.dumps(arguments or {}, default=str).lower()
        if "lib_component" in blob or ".schlib" in blob:
            return "symbol"
        if "lib_footprint" in blob or ".pcblib" in blob:
            return "footprint"
    return None


# --------------------------------------------------------------------------
# Workspace and state file
# --------------------------------------------------------------------------

def workspace() -> Optional[Path]:
    """The design workspace: EDA_AGENT_DESIGN_WORKSPACE, else
    EDA_AGENT_DOCS_ROOT (a workspace or its .eda), else the nearest folder
    at or above the current directory that has .eda-agent or .eda.

    Not EDA_AGENT_WORKSPACE: that is the bridge's exchange folder."""
    env = os.environ.get("EDA_AGENT_DESIGN_WORKSPACE", "").strip()
    if env:
        return Path(env)
    docs = os.environ.get("EDA_AGENT_DOCS_ROOT", "").strip()
    if docs:
        path = Path(docs)
        return path.parent if path.name.lower() == ".eda" else path
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / ".eda-agent").is_dir() or (folder / ".eda").is_dir():
            return folder
    return None


def _state_path(ws: Optional[Path]) -> Optional[Path]:
    return (ws / ".eda" / "rules-gate.json") if ws else None


def read_state(ws: Optional[Path] = None) -> dict:
    path = _state_path(ws or workspace())
    if not path or not path.exists():
        return {"unverified": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"unverified": {}}
    except (OSError, ValueError):
        return {"unverified": {}}


def _write_state(data: dict, ws: Optional[Path]) -> None:
    path = _state_path(ws)
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        replace_with_retry(tmp, path)
    except OSError:
        pass  # the gate never breaks a tool over a state file


def mark_edited(kind: str, tool: str, ws: Optional[Path] = None) -> None:
    ws = ws or workspace()
    with _lock:
        data = read_state(ws)
        entry = data.setdefault("unverified", {}).setdefault(
            kind, {"since": time.strftime("%Y-%m-%dT%H:%M:%S"), "tools": []})
        if tool not in entry["tools"]:
            entry["tools"].append(tool)
        _write_state(data, ws)


def mark_verified(kind: str, item: str = "", ws: Optional[Path] = None) -> None:
    """Called by a verification tool when every check for ``kind`` passed."""
    ws = ws or workspace()
    with _lock:
        data = read_state(ws)
        data.setdefault("unverified", {}).pop(kind, None)
        data.setdefault("verified", []).append(
            {"kind": kind, "item": item, "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        data["verified"] = data["verified"][-50:]
        _write_state(data, ws)


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------

def rules_for(kind: str, ws: Optional[Path] = None) -> list[dict]:
    from . import skills_catalog as sc

    try:
        skills, _ = sc.load_all(ws or workspace())
    except Exception as exc:  # noqa: BLE001  no rules is reported, not fatal
        return [{"id": "rules.unreadable", "severity": "must",
                 "rule": f"The rules could not be read ({exc}); fix that first."}]
    rules = sc.query_rules(skills, applies_to=kind)
    if kind != "any":
        rules += [r for r in sc.query_rules(skills, category="workflow")
                  if r not in rules]
    return [r.to_dict() for r in rules]


def load(kind: str, ws: Optional[Path] = None) -> list[dict]:
    """Return the rules for ``kind`` and mark them loaded now."""
    rules = rules_for(kind, ws)
    with _lock:
        _loaded[kind] = time.monotonic()
    return rules


def is_loaded(kind: str) -> bool:
    with _lock:
        at = _loaded.get(kind)
    return at is not None and time.monotonic() - at < TTL_S


def needs_plan(tool: str, arguments: Optional[dict] = None) -> bool:
    """Whether ``tool`` would make a new item nobody planned. A call that
    only previews (a ``confirm`` tool without it) makes nothing."""
    if tool not in _NEW_ITEM or is_loaded(_PLAN):
        return False
    return not tool.startswith("altium365_") or bool((arguments or {}).get("confirm"))


def reset() -> None:
    with _lock:
        _loaded.clear()


class RulesNotLoaded(Exception):
    """Raised by the gate; the message carries the rules."""


class PlanFirst(RulesNotLoaded):
    """Raised by the gate for a new item the library was not asked about."""


def before_call(tool: str, arguments: Optional[dict]) -> Optional[str]:
    """Gate one tool call. Raises RulesNotLoaded when the rules for the
    object it edits are not loaded; returns the kind when the call may go
    on and edits a library object, else None."""
    if not enabled():
        return None
    kind = object_kind(tool, arguments)
    if kind is None:
        return None
    unplanned = needs_plan(tool, arguments)
    if not is_loaded(kind):
        rules = load(kind)
        lines = [f"RULES_NOT_LOADED: {tool} edits a {kind}. Nothing was changed. "
                 f"These are the rules for {kind} work in this workspace "
                 f"(generic plus the workspace's own). Read them, plan the edit "
                 f"to follow every MUST rule, then call {tool} again. Before "
                 f"handing the item over, verify it against them."]
        for r in rules:
            vals = r.get("params")
            extra = f" [{', '.join(f'{k}={v}' for k, v in vals.items())}]" if vals else ""
            lines.append(f"- {r.get('severity', '').upper()} {r.get('id')}: "
                         f"{r.get('rule')}{extra}")
        if unplanned:
            lines.append(_PLAN_FIRST.format(tool=tool))
        raise RulesNotLoaded("\n".join(lines))
    if unplanned:
        raise PlanFirst(_PLAN_FIRST.format(tool=tool))
    return kind


def after_call(kind: Optional[str], tool: str) -> None:
    if tool in PLANNERS:
        with _lock:
            _loaded[_PLAN] = time.monotonic()
    if kind:
        mark_edited(kind, tool)


def check_results(kind: str, item: str, results: dict[str, str],
                  ws: Optional[Path] = None,
                  machine: Optional[dict[str, str]] = None) -> dict:
    """Record a rule-by-rule check of one item.

    ``results`` maps rule id -> "pass", "fail: why" or "n/a: why". Every
    MUST rule for ``kind`` has to be answered, so no rule is skipped by
    silence; the item counts as verified only when none failed.

    ``machine`` holds the verdicts of the automatic checks
    (``lib_verify_item``). An automatic verdict always wins over a typed
    one, so a typed "pass" never hides a failed check, and a rule in
    ``library_verify.AUTOMATIC_ONLY`` counts only with an automatic
    "pass": typed answers for it are ignored.
    """
    try:
        from .library_verify import AUTOMATIC_ONLY
    except ImportError:  # pragma: no cover  the module ships with the gate
        AUTOMATIC_ONLY = frozenset()
    try:
        from .library_verify import PRESAVE_ONLY
    except ImportError:  # pragma: no cover
        PRESAVE_ONLY = frozenset()
    rules = rules_for(kind, ws)
    machine = {k: str(v).strip() for k, v in (machine or {}).items()}
    typed = {k: v for k, v in (results or {}).items()
             if k not in machine and k not in AUTOMATIC_ONLY}
    ignored = sorted(k for k in (results or {})
                     if k in AUTOMATIC_ONLY and k not in machine)
    results = {**typed, **machine}
    must = [r["id"] for r in rules if r.get("severity") == "must"]
    needs_check = [rid for rid in must if rid in AUTOMATIC_ONLY and rid not in machine]
    missing = [rid for rid in must if rid not in results and rid not in needs_check]
    norm = {k: str(v).strip() for k, v in (results or {}).items()}
    bad = [k for k, v in norm.items()
           if not re.match(r"^(pass|fail|n/a)\b", v, re.IGNORECASE)]
    failed = {k: v for k, v in norm.items() if v.lower().startswith("fail")}
    na_without_reason = [k for k, v in norm.items()
                         if v.lower().startswith("n/a") and len(v) < 6]
    ok = (not missing and not bad and not failed and not na_without_reason
          and not needs_check)
    if ok:
        mark_verified(kind, item, ws)
    out = {"ok": ok, "kind": kind, "item": item, "must_rules": len(must),
           "missing": missing, "malformed": bad, "failed": failed,
           "na_without_reason": na_without_reason,
           "next": ("verified; the hand-over gate is clear for " + kind) if ok else
                   "fix the failures and answer every MUST rule (pass, fail: why, "
                   "n/a: why), then call again"}
    if needs_check or ignored:
        out["needs_automatic_check"] = needs_check
        out["typed_answers_ignored"] = ignored
        if needs_check:
            presave = [r for r in needs_check if r in PRESAVE_ONLY]
            others = [r for r in needs_check if r not in PRESAVE_ONLY]
            steps = []
            if others:
                steps.append("run lib_verify_item on the item: " + ", ".join(others)
                             + " count only from its automatic check, never from a typed "
                             "answer.")
            if presave:
                steps.append("run lib_presave_check on the item: " + ", ".join(presave)
                             + " need the server copy and where-used, which only it reads.")
            out["next"] = " ".join(steps) + " " + out["next"]
    return out


# --------------------------------------------------------------------------
# Claude Code Stop hook
# --------------------------------------------------------------------------

def stop_check(hook_input: dict[str, Any], ws: Optional[Path] = None) -> tuple[int, str]:
    """(exit code, message) for the Stop hook. 2 blocks the stop."""
    if hook_input.get("stop_hook_active"):
        return 0, ""  # already reminded once in this stop; never loop
    data = read_state(ws or workspace())
    pending = data.get("unverified") or {}
    if not pending:
        return 0, ""
    lines = ["Library items were edited and not verified against the rules: "
             + ", ".join(f"{k} (tools: {', '.join(v.get('tools', []))})"
                         for k, v in pending.items()),
             "Before handing over: check every MUST rule for these kinds "
             "(`eda-agent skills rules --applies-to <kind> --severity must`), "
             "run the item's verification, and say plainly what was not checked."]
    return 2, "\n".join(lines)
