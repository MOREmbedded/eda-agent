# SPDX-License-Identifier: Apache-2.0
"""Run another program for a simulation job: detached, watched, stoppable.

Hertzon, FYPA and FYTA are GPL or AGPL programs that the user installs.
eda-agent never imports them: it starts their documented command line,
and reads the files and the JSON they write. What the three have in
common lives here; each program's own command line and results are read in
its own module.

A run's folder holds what ``program_runner.py`` writes (``progress.jsonl``,
``summary.json``, ``exit.json``), its own output in ``runner.log``, and
``run.json`` with the process id and the command.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

RUNNER = Path(__file__).with_name("program_runner.py")


def child_env() -> dict[str, str]:
    """The environment for another program: this one, without what points a
    Python at this process's packages. Each program runs its own Python in
    its own environment, which a PYTHONPATH or PYTHONHOME from here would
    break."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
                                "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__", "VIRTUAL_ENV")}
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace") if data else ""


def json_from(raw: str) -> Optional[dict]:
    """The JSON object a command printed; a line of other output before it
    (a warning from the environment) is skipped."""
    raw = raw.strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except ValueError:
        pass
    start = raw.find("{")
    if start > 0:
        try:
            data = json.loads(raw[start:])
            return data if isinstance(data, dict) else None
        except ValueError:
            return None
    return None


def read_json(path: str | Path) -> Optional[dict]:
    try:
        return json_from(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def start(folder: str | Path, cmd: list[str], python: str = "") -> int:
    """Start ``cmd`` in ``folder`` as a detached process watched by
    ``program_runner.py``; return the watcher's process id."""
    from ..noconsole import no_window
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for stale in ("exit.json", "summary.json", "progress.jsonl", "run.json"):
        (folder / stale).unlink(missing_ok=True)
    full = [python or sys.executable, "-I", str(RUNNER), str(folder), "--", *cmd]
    with open(folder / "runner.log", "w", encoding="utf-8") as log:
        proc = subprocess.Popen(full, cwd=str(folder), stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, env=child_env(),
                                **no_window())
    (folder / "run.json").write_text(json.dumps(
        {"pid": proc.pid, "started": time.time(), "cli": cmd[0], "args": cmd[1:]}, indent=1),
        encoding="utf-8")
    return proc.pid


def alive(pid: int) -> bool:
    import psutil
    if pid <= 0 or not psutil.pid_exists(pid):
        return False
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except Exception:  # noqa: BLE001 - cannot inspect it: count it as running
        return True


def ended(folder: str | Path) -> dict[str, Any]:
    """``{"state": "not_started" | "running" | "over" | "vanished"}``, with
    ``code`` and ``error`` once it is over and ``elapsed_s`` while it runs."""
    folder = Path(folder)
    run = read_json(folder / "run.json")
    if not run:
        return {"state": "not_started"}
    out = read_json(folder / "exit.json")
    if out is None and alive(int(run.get("pid") or 0)):
        return {"state": "running",
                "elapsed_s": round(time.time() - float(run.get("started") or time.time()))}
    if out is None:
        # Read once more: the runner may have finished between the two reads.
        out = read_json(folder / "exit.json")
    if out is None:
        return {"state": "vanished"}
    return {"state": "over", "code": int(out.get("code", -1)), "error": str(out.get("error") or "")}


def tail(folder: str | Path, size: int = 1500) -> str:
    """The ends of what the program and its watcher said."""
    parts = []
    for name in ("progress.jsonl", "runner.log"):
        try:
            t = (Path(folder) / name).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if t:
            parts.append(f"--- {name}\n{t[-size:]}")
    return "\n".join(parts)


def last_line(folder: str | Path) -> str:
    """The last thing the program said on stderr."""
    try:
        lines = (Path(folder) / "progress.jsonl").read_text(
            encoding="utf-8", errors="replace").strip().splitlines()
    except OSError:
        return ""
    return lines[-1].strip() if lines else ""


def stop(folder: str | Path) -> bool:
    """Stop the watcher and the programs under it."""
    run = read_json(Path(folder) / "run.json") or {}
    pid = int(run.get("pid") or 0)
    if pid <= 0:
        return False
    import psutil
    try:
        root = psutil.Process(pid)
        procs = root.children(recursive=True) + [root]
    except psutil.Error:
        return False
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=5)
    return True
