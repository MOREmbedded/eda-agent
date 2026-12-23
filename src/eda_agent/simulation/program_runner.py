# SPDX-License-Identifier: Apache-2.0
"""Watch one run of another program and record how it ended.

Started by ``eda_agent.simulation.program.start`` as its own process
(``python -I program_runner.py FOLDER -- CMD ...``), so a solve outlives
the eda-agent session that started it. The programs are GPL or AGPL
(Hertzon, FYPA, FYTA): they are only ever run as programs, never
imported, and this file uses the standard library alone.

In ``FOLDER`` it writes:

- ``progress.jsonl``: what the program says on stderr (Hertzon's progress
  events, one JSON object per line; the others' log lines),
- ``summary.json``: what it prints on stdout (its JSON answer),
- ``exit.json``: ``{"code": <exit code>, "finished": <time>}`` once the
  program has ended. Its presence is what marks the run as over.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time


#: Waits before each retry of the final rename. Same window as
#: eda_agent.atomicfile, which this program does not import: a Windows
#: scanner may hold the freshly written target for a few milliseconds.
_BACKOFF = (0.05, 0.1, 0.2, 0.4, 0.8)


def _write_exit(folder: str, code: int, error: str = "") -> None:
    data = {"code": int(code), "finished": time.time()}
    if error:
        data["error"] = error
    tmp = os.path.join(folder, "exit.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    target = os.path.join(folder, "exit.json")
    for wait in _BACKOFF:
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, target)


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("usage: program_runner.py FOLDER -- CMD [ARGS...]", file=sys.stderr)
        return 2
    folder, cmd = argv[0], argv[2:]
    # No console window on Windows (0 elsewhere, where the flag does not exist).
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        with open(os.path.join(folder, "summary.json"), "wb") as out, \
                open(os.path.join(folder, "progress.jsonl"), "wb") as err:
            proc = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, creationflags=flags)
            code = proc.wait()
    except OSError as exc:
        _write_exit(folder, 127, f"could not start {cmd[0]}: {exc}")
        return 127
    _write_exit(folder, code)
    return 0


if __name__ == "__main__":  # pragma: no cover - run as a program
    sys.exit(main(sys.argv[1:]))
