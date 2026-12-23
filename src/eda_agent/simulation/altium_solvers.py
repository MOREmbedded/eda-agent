# SPDX-License-Identifier: Apache-2.0
"""FYPA and FYTA as a second opinion on a board's supply drop and heat.

FYPA (https://github.com/anarthrous-eda/FYPA, DC power delivery) and FYTA
(https://github.com/anarthrous-eda/FYTA, board temperature) are
AGPL-3.0-or-later finite-element programs that read a saved ``.PcbDoc``
by themselves. eda-agent never imports them and holds none of their code:
it runs their documented command lines as separate programs, on the job's
own copy of the board, and reads the JSON they write.

Because they share neither code nor board reader with eda-agent, agreement
means something: the copper was read twice, meshed twice (their triangles,
our grid) and solved twice.

Each is found through its setting (``EDA_AGENT_FYPA``, ``EDA_AGENT_FYTA``):
the folder of its source checkout with its ``.venv``, or its program.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from . import board_checks as bc
from . import program
from .engine import EXTERNAL, Engine, EngineError, EngineInfo

_exe = ".exe" if sys.platform == "win32" else ""
PROGRAMS = {"fypa": ("FYPA", "EDA_AGENT_FYPA"), "fyta": ("FYTA", "EDA_AGENT_FYTA")}


def find(name: str) -> dict[str, Any]:
    """``{"available", "command", "path", "how"}`` for ``fypa`` or ``fyta``."""
    title, env = PROGRAMS[name]
    named = os.environ.get(env, "").strip().strip('"')
    if named:
        p = Path(named).expanduser()
        cmd = _command_in(p, title) if p.is_dir() else _command_of(p, title)
        if cmd:
            return {"available": True, "command": cmd, "path": cmd[-1], "how": env}
        return {"available": False, "command": [], "path": "",
                "how": f"{env}={named} is neither {title} nor a {title} folder with its .venv"}
    on_path = shutil.which(title) or shutil.which(title.lower())
    if on_path:
        return {"available": True, "command": [on_path], "path": on_path, "how": "PATH"}
    return {"available": False, "command": [], "path": "",
            "how": f"not found: set {env} to the {title} folder"}


def version(name: str, timeout: float = 60.0) -> str:
    """What the program says to ``--version``; empty when it says nothing."""
    from ..noconsole import no_window
    found = find(name)
    if not found["available"]:
        return ""
    try:
        cp = subprocess.run([*found["command"], "--version"], capture_output=True,
                            timeout=timeout, env=program.child_env(),
                            stdin=subprocess.DEVNULL, **no_window())
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"\d+\.\d+(?:\.\d+)?\S*", program.text(cp.stdout))
    return m.group(0) if m else ""


def _command_in(folder: Path, title: str) -> list[str]:
    script = folder / f"{title}.py"
    if script.is_file():
        return _command_of(script, title)
    program_file = folder / f"{title}{_exe}"
    return [str(program_file)] if _exe and program_file.is_file() else []


def _command_of(path: Path, title: str) -> list[str]:
    if not path.is_file():
        return []
    if path.suffix.lower() != ".py":
        return [str(path)]
    for rel in ("Scripts/python.exe", "bin/python"):
        python = path.parent / ".venv" / rel
        if python.is_file():
            return [str(python), str(path)]
    return []


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class _AltiumFileEngine(Engine):
    """What the two have in common: a copy of the ``.PcbDoc`` in the work
    folder, one detached run, one JSON answer."""

    name = ""

    def check(self, kind, spec, inputs):
        problems = []
        design = str(inputs.get("pcbdoc") or "")
        if not design:
            problems.append(f"{self.info.title} reads the saved board itself: "
                            "give the .PcbDoc as input pcbdoc")
        elif Path(design).suffix.lower() != ".pcbdoc":
            problems.append("pcbdoc is a .PcbDoc file")
        return problems

    def _start(self, folder: Path, args: list[str]) -> dict[str, Any]:
        found = find(self.name)
        if not found["available"]:
            raise EngineError(f"{self.info.title} is not installed or not found ({found['how']})")
        pid = program.start(folder, [*found["command"], *args])
        return {"state": "running", "pid": pid}

    def _copy(self, job, folder: Path) -> Path:
        """The board under a plain name in the work folder: neither program
        ever sees the user's own file or writes beside it."""
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "board.PcbDoc"
        shutil.copyfile(job.input_path("pcbdoc"), target)
        return target

    def answer(self, job, folder: Path) -> Optional[dict]:
        raise NotImplementedError

    def results(self, job, folder: Path, report: dict) -> dict[str, Any]:
        raise NotImplementedError

    def poll(self, job, folder):
        folder = Path(folder)
        st = program.ended(folder)
        if st["state"] == "running":
            return {**st, "message": program.last_line(folder)[:200]
                    or f"starting {self.info.title}"}
        if st["state"] != "over":
            return {"state": "failed", "error": f"the {self.info.title} run stopped without "
                                                "saying how it ended",
                    "log_tail": program.tail(folder)}
        report = self.answer(job, folder) if st["code"] == 0 else None
        if report is None:
            why = st["error"] or program.last_line(folder) or f"exit code {st['code']}"
            return {"state": "failed", "error": f"{self.info.title}: {why}",
                    "log_tail": program.tail(folder)}
        try:
            return {"state": "done", **self.results(job, folder, report)}
        except (EngineError, KeyError, TypeError, ValueError) as exc:
            return {"state": "failed", "log_tail": program.tail(folder),
                    "error": str(exc) if isinstance(exc, EngineError)
                    else f"{self.info.title}'s report was not understood "
                         f"({type(exc).__name__}: {exc})"}

    def cancel(self, job, folder):
        return program.stop(folder)


class FypaEngine(_AltiumFileEngine):
    name = "fypa"
    info = EngineInfo(
        "fypa", "FYPA", "fypa", "AGPL-3.0-or-later (own process)", EXTERNAL, ("pdn-dc",),
        summary="Finite-element DC power delivery that reads the .PcbDoc itself: a second "
                "opinion on sim_pdn_ir_drop. Seconds to minutes.",
        strengths=("its own board reader", "triangle mesh with a self-check"),
        homepage="https://github.com/anarthrous-eda/FYPA")
    _QUALITY = {"draft": "draft", "standard": "standard", "fine": "accurate"}

    def check(self, kind, spec, inputs):
        problems = super().check(kind, spec, inputs) + bc.check_pdn(spec)
        if len(spec.get("sources") or []) != 1:
            problems.append("FYPA takes one source per rail")
        return problems

    def run(self, job, folder, progress):
        from ..pdn.ir_drop import resolve_pads
        sp, folder = job.spec, Path(folder)
        progress("describing the rail to FYPA", 0.02)
        board, _stack = bc.load_board(job)
        net, ret = str(sp["net"]), str(sp.get("return_net") or "GND")
        src = sp["sources"][0]
        pads = resolve_pads(board, net, src)
        parts = sorted({p.comp for p in pads})
        if len(parts) != 1 or not parts[0]:
            raise EngineError(f"the source must be one part with pads on {net}")
        loads = bc.sink_parts(board, net, sp["sinks"])
        design = self._copy(job, folder)
        (folder / "rail.pdn.json").write_text(json.dumps(
            rail_file(net, ret, float(src["volts"]), parts[0], [p.name for p in pads],
                      [(part, names, float(snk["amps"])) for snk, part, names in loads]),
            indent=1), encoding="utf-8")
        args = ["check", str(design), "--pdn-json", str(folder / "rail.pdn.json"),
                "--quality", self._QUALITY[sp.get("quality") or "standard"],
                "--detail", "all", "--no-cache", "-o", str(folder / "report.json")]
        return self._start(folder, args)

    def answer(self, job, folder):
        return program.read_json(folder / "report.json")

    def results(self, job, folder, report):
        sp = job.spec
        net = str(sp["net"])
        rail = next((r for r in report["rails"] if net in (r.get("members") or [r["name"]])), None)
        if rail is None or not rail.get("loads"):
            raise EngineError(f"FYPA found no loaded rail {net} on the board; its own reading of "
                              "the board has " + ", ".join(r["name"] for r in report["rails"][:20]))
        board, _stack = bc.load_board(job)
        asked = {part: float(snk["amps"]) for snk, part, _ in
                 bc.sink_parts(board, net, sp["sinks"])}
        got = {row["label"]: float(row["current_a"]) for row in rail["loads"]}
        if set(got) != set(asked) or any(abs(got[k] - asked[k]) > 1e-6 for k in asked):
            raise EngineError(
                f"the board carries its own PDN_ annotations for {net}, which FYPA puts before "
                f"the ones given here: it solved {got}, asked was {asked}")
        # FYPA solves every rail the board's PDN_ parameters load, all at
        # once, so their currents share the return copper with this one.
        others = [r["name"] for r in report["rails"] if r is not rail and r.get("loads")]
        rows = []
        for r in rail["loads"]:
            back = float(r["return_drop_v"]) if _finite(r.get("return_drop_v")) else 0.0
            rows.append({"part": r["label"], "supply_mv": (float(r["drop_v"]) - back) * 1e3,
                         "return_mv": None if others else back * 1e3})
        out = bc.pdn_metrics(rows, float(sp["sources"][0]["volts"]),
                             float(rail["loss_w"]) if _finite(rail.get("loss_w")) else None,
                             float(sp.get("max_drop_pct") or 0.0))
        own = report.get("self_check") or {}
        if own.get("status"):
            out["verdicts"].append({"check": "fypa-self-check", "pass": own["status"] == "ok",
                                    "detail": str(own.get("reason") or own["status"])})
        out["files"] = {"report": "report.json", "rail": "rail.pdn.json"}
        out["notes"] = [f"FYPA {report.get('fypa_version', '')}, "
                        f"{report.get('solve_quality', '')} mesh; it takes copper at "
                        "1.68e-8 ohm m where eda-agent takes 1.7241e-8 (IACS), so the same "
                        "copper drops 2.6 % less"]
        if others:
            out["notes"].append(
                f"the board's own PDN_ parameters load {len(others)} more rail(s) "
                f"({', '.join(others[:8])}): their current is in the return copper too, so the "
                "return's rise and the totals are left out here")
        out["notes"] += [str(m)[:300] for m in (report.get("messages") or [])[:10]]
        return out


def rail_file(net: str, ret: str, volts: float, source: str, source_pads: list[str],
              loads: list[tuple[str, list[str], float]]) -> dict[str, Any]:
    """One rail as the power-tree file (``tomachie-pdn``) that FYPA's
    ``--pdn-json`` reads."""
    def pins(part: str, names: list[str]) -> list[str]:
        return [f"{part}_{n}" for n in names]
    return {"schema": "tomachie-pdn", "schema_version": 1, "spec_revision": 3,
            "ground_nets": [ret],
            "rails": [{
                "name": net,
                "voltage": {"nominal": volts, "min": "not_specified", "max": "not_specified",
                            "basis": "net_name"},
                "source": {"role": "board_input", "refdes": source,
                           "pins": pins(source, source_pads), "output_net": net,
                           "output_path": []},
                "loads": [{"role": "ic", "refdes": part, "pins": pins(part, names),
                           "current": {"amps": amps}} for part, names, amps in loads]}],
            "regulators": []}


class FytaEngine(_AltiumFileEngine):
    name = "fyta"
    info = EngineInfo(
        "fyta", "FYTA", "fyta", "AGPL-3.0-or-later (own process)", EXTERNAL, ("board-thermal",),
        summary="Finite-element board temperature that reads the .PcbDoc itself: a second "
                "opinion on sim_thermal_analysis. Seconds to minutes.",
        strengths=("its own board reader", "triangle mesh, two-resistor package models"),
        homepage="https://github.com/anarthrous-eda/FYTA")

    def check(self, kind, spec, inputs):
        return super().check(kind, spec, inputs) + bc.check_thermal(spec)

    def run(self, job, folder, progress):
        from ..thermal.solver import match_powers
        sp, folder = job.spec, Path(folder)
        progress("describing the loads to FYTA", 0.02)
        board, _stack = bc.load_board(job)
        try:
            powers = match_powers(board, dict(sp["powers"]))
        except ValueError as exc:
            raise EngineError(str(exc)) from exc
        design = self._copy(job, folder)
        flow = float(sp.get("airflow_ms") or 0.0)
        args = ["run", str(design), "--json", "--ambient", f"{float(sp.get('ambient_c', 25.0)):g}",
                "--orientation", str(sp.get("orientation") or "horizontal"),
                "--h-mode", "forced" if flow > 0 else "natural",
                "--mesh-quality", str(sp.get("quality") or "standard")]
        if flow > 0:
            args += ["--air-speed", f"{flow:g}"]
        if sp.get("altitude_m"):
            args += ["--altitude", f"{float(sp['altitude_m']):g}"]
        for ref, watts in sorted(powers.items()):
            args += ["--power", f"{ref}={watts:g}"]
        (folder / "powers.json").write_text(json.dumps(powers), encoding="utf-8")
        return self._start(folder, args)

    def answer(self, job, folder):
        return program.read_json(folder / "summary.json")

    def results(self, job, folder, report):
        asked = program.read_json(folder / "powers.json") or {}
        total = sum(asked.values())
        if abs(float(report["power_w"]) - total) > 1e-3 * max(total, 1e-3):
            others = [f"{p['designator']} {p['power_w']:g} W" for p in report["parts"]
                      if p["designator"] not in asked and p.get("power_w")]
            raise EngineError(f"FYTA solved {float(report['power_w']):g} W, asked was {total:g} W: "
                              "the design's own parameters add " + (", ".join(others) or "the rest"))
        parts = [{"ref": p["designator"], "board_c": float(p["t_board_c"]),
                  "junction_c": p.get("t_junction_c"), "tj_max_c": p.get("tj_max_c")}
                 for p in report["parts"] if p["designator"] in asked and _finite(p["t_board_c"])]
        peak = max(float(layer["t_max_c"]) for layer in report["layers"])
        out = bc.thermal_metrics(float(report["ambient_c"]), peak, parts)
        solver = report.get("solver") or {}
        if "converged" in solver:
            out["verdicts"].append({"check": "fyta-converged", "pass": bool(solver["converged"]),
                                    "detail": f"{solver.get('iterations', '?')} iterations"})
        out["files"] = {"report": "summary.json"}
        out["notes"] = [f"FYTA {report.get('fyta_version', '')}, air model "
                        f"{report.get('air_model', '')}"]
        out["notes"] += [str(a)[:300] for a in (report.get("assumptions") or [])[:15]]
        return out
