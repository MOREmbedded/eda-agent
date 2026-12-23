# SPDX-License-Identifier: Apache-2.0
"""Board checks two independent solvers can both answer.

``pdn-dc`` is the DC drop of one supply rail, ``board-thermal`` the steady
temperatures of a board. eda-agent's own solvers run them on a saved
LayoutBoard; FYPA and FYTA (``altium_solvers``) run them on the saved
``.PcbDoc``. The metric names here are the ones both sides use, so
``sim_job_compare`` sets the answers side by side.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

from ..units import MILS_PER_MM
from .engine import EngineError, Progress, metric

QUALITIES = ("draft", "standard", "fine")
#: What FYPA's command line solves with and has no option for. A pdn-dc job
#: takes the same values, so that a difference is one of method.
PDN_TEMP_C = 20.0
PDN_PLATING_UM = 25.0

BOARD_INPUTS = {
    "board": "a saved LayoutBoard (.json, from si_board_snapshot)",
    "stackup": "a saved pcb_get_layer_stackup reply (.json), optional",
}

PDN_SPEC: dict[str, tuple[str, bool, str]] = {
    "net": ("text", True, "the supply net"),
    "sources": ("list", True, "[{ref or pads, volts}], as sim_pdn_ir_drop takes them"),
    "sinks": ("list", True, "[{ref or pads, amps, name}], one part each"),
    "return_net": ("text", False, "the return net (default GND)"),
    "max_drop_pct": ("number", False, "fail a sink whose drop, return included, is above this"),
    "cell_mils": ("number", False, "eda-agent's grid cell; empty picks one"),
    "quality": ("text", False, "FYPA's mesh: draft, standard or fine"),
}

THERMAL_SPEC: dict[str, tuple[str, bool, str]] = {
    "powers": ("object", True, "{designator: watts}"),
    "packages": ("object", False, "{designator: {theta_jb, theta_jc, tj_max_c}} from the "
                 "datasheet, for eda-agent; FYTA takes them from the design's parameters"),
    "ambient_c": ("number", False, "air temperature, deg C (default 25)"),
    "orientation": ("text", False, "horizontal (default) or vertical"),
    "airflow_ms": ("number", False, "forced air along the board, m/s; empty for still air"),
    "altitude_m": ("number", False, "thins the air"),
    "cell_mils": ("number", False, "eda-agent's grid cell; empty picks one"),
    "quality": ("text", False, "FYTA's mesh: draft, standard or fine"),
}


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_quality(spec: dict[str, Any]) -> list[str]:
    q = spec.get("quality")
    return [] if not q or q in QUALITIES else [f"quality is one of {', '.join(QUALITIES)}"]


def check_pdn(spec: dict[str, Any]) -> list[str]:
    from ..pdn.ir_drop import IRDropError, check_specs
    problems = check_quality(spec)
    try:
        check_specs(list(spec.get("sources") or []), list(spec.get("sinks") or []))
    except IRDropError as exc:
        problems.append(str(exc))
    return problems


def check_thermal(spec: dict[str, Any]) -> list[str]:
    problems = check_quality(spec)
    powers = spec.get("powers") or {}
    if not isinstance(powers, dict) or not powers \
            or not all(_number(v) and v >= 0 for v in powers.values()):
        problems.append("powers is {designator: watts}, with at least one part")
    if str(spec.get("orientation") or "horizontal") not in ("horizontal", "vertical"):
        problems.append("orientation is horizontal or vertical")
    return problems


def load_board(job):
    """(LayoutBoard, Stack) of a job's saved inputs."""
    from ..emc.stack import assumed_stack, stack_from_stackup
    from ..layout.model import LayoutBoard
    try:
        board = LayoutBoard.load(job.input_path("board"))
        if "stackup" in job.inputs:
            stackup = json.loads(job.input_path("stackup").read_text(encoding="utf-8"))
            return board, stack_from_stackup(stackup, board.layers)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError(f"the board or stackup file could not be read: {exc}") from exc
    return board, assumed_stack(board.layers)


def sink_parts(board, net: str, sinks: list[dict]) -> list[tuple[dict, str, list[str]]]:
    """Each sink with the one part it is on and that part's pads on ``net``."""
    from ..pdn.ir_drop import _label, resolve_pads
    out, seen = [], set()
    for snk in sinks:
        pads = resolve_pads(board, net, snk)
        parts = sorted({p.comp for p in pads})
        if len(parts) != 1 or not parts[0]:
            raise EngineError(f"{_label(snk)}: name one part with pads on {net}"
                              + (f" (it names {', '.join(parts)})" if parts else ""))
        if parts[0] in seen:
            raise EngineError(f"{parts[0]} is named twice: give it one current")
        seen.add(parts[0])
        out.append((snk, parts[0], [p.name for p in pads]))
    return out


def pdn_metrics(rows: list[dict[str, Any]], volts: float, loss_w: Optional[float],
                max_drop_pct: float = 0.0) -> dict[str, Any]:
    """The shared answer of a pdn-dc job from ``rows`` of ``{part,
    supply_mv, return_mv}``. ``return_mv`` None (the return path carries
    other rails' current too) leaves the totals and the limit out."""
    metrics: dict[str, Any] = {}
    verdicts = []
    if all(r["return_mv"] is not None for r in rows):
        worst = max(rows, key=lambda r: r["supply_mv"] + r["return_mv"])
        total = worst["supply_mv"] + worst["return_mv"]
        metrics["worst_drop_mv"] = metric(round(total, 4), "mV", "Worst drop, return included",
                                          at=worst["part"])
        metrics["worst_drop_pct"] = metric(round(total / volts / 10, 4), "%",
                                           "Worst drop of the rail voltage")
        if max_drop_pct and max_drop_pct > 0:
            pct = metrics["worst_drop_pct"]["value"]
            verdicts.append({"check": "drop", "pass": pct <= max_drop_pct,
                             "detail": f"{worst['part']}: {pct:.3g} % against {max_drop_pct:g} %"})
    for r in rows:
        metrics[f"supply_drop_mv:{r['part']}"] = metric(
            round(r["supply_mv"], 4), "mV", f"Drop in the supply copper to {r['part']}")
        if r["return_mv"] is not None:
            metrics[f"return_rise_mv:{r['part']}"] = metric(
                round(r["return_mv"], 4), "mV", f"Rise of the return under {r['part']}")
    if loss_w is not None:
        metrics["supply_loss_mw"] = metric(round(loss_w * 1e3, 4), "mW",
                                           "Heat in the supply copper")
    return {"metrics": metrics, "verdicts": verdicts}


def run_pdn(job, folder: Path, progress: Progress) -> dict[str, Any]:
    """The rail on eda-agent's own solver, at FYPA's fixed conditions."""
    from ..pdn import ir_drop as ir
    sp = job.spec
    board, stack = load_board(job)
    net, ret = str(sp["net"]), str(sp.get("return_net") or "GND")
    parts = sink_parts(board, net, sp["sinks"])
    progress("solving the copper as a resistor network", 0.2)
    sinks = [{**snk, "name": part} for snk, part, _pads in parts]
    try:
        res = ir.analyse(board, net, stack, list(sp["sources"]), sinks, return_net=ret,
                         cell_mils=float(sp.get("cell_mils") or 0.0), temp_c=PDN_TEMP_C,
                         plating_mils=PDN_PLATING_UM / 1000 * MILS_PER_MM)
    except (ir.IRDropError, ValueError) as exc:
        raise EngineError(str(exc)) from exc
    rows = [{"part": up["sink"], "supply_mv": up["drop_mv"], "return_mv": back["drop_mv"]}
            for up, back in zip(res["supply"]["sinks"], res["return"]["sinks"])]
    public = {k: ir.public(v) for k, v in res.items() if k != "rails"}
    (folder / "ir_drop.json").write_text(json.dumps(public, indent=1), encoding="utf-8")
    out = pdn_metrics(rows, max(float(s["volts"]) for s in sp["sources"]),
                      float(res["supply"]["loss_w"]), float(sp.get("max_drop_pct") or 0.0))
    out["files"] = {"report": "ir_drop.json"}
    out["notes"] = [f"copper at {PDN_TEMP_C:g} C, 1.7241e-8 ohm m (IACS), "
                    f"{PDN_PLATING_UM:g} um plating"]
    if stack.assumed:
        out["notes"].append("no stackup given: a 1.6 mm FR-4 stack is assumed")
    return out


def thermal_metrics(ambient_c: float, peak_c: float,
                    parts: list[dict[str, Any]]) -> dict[str, Any]:
    """The shared answer of a board-thermal job from the board's peak and
    ``parts`` of ``{ref, board_c, junction_c, tj_max_c}``. The figures are
    rises over the ambient: a ratio of two temperatures in deg C would
    say nothing about how well two solvers agree."""
    def rise(t: float, label: str) -> dict[str, Any]:
        return metric(round(t - ambient_c, 2), "K", label + ", above ambient",
                      display=f"{t - ambient_c:.1f} K ({t:.1f} C)")
    metrics = {"board_peak_rise_k": rise(peak_c, "Hottest copper")}
    verdicts = []
    for p in parts:
        metrics[f"board_rise_k:{p['ref']}"] = rise(p["board_c"], f"Board under {p['ref']}")
        if _number(p.get("junction_c")):
            metrics[f"junction_rise_k:{p['ref']}"] = rise(p["junction_c"],
                                                          f"Junction of {p['ref']}")
            if _number(p.get("tj_max_c")):
                verdicts.append({"check": f"junction:{p['ref']}",
                                 "pass": p["junction_c"] <= p["tj_max_c"],
                                 "detail": f"{p['junction_c']:.1f} C against "
                                           f"{p['tj_max_c']:g} C"})
    return {"metrics": metrics, "verdicts": verdicts}


def run_thermal(job, folder: Path, progress: Progress) -> dict[str, Any]:
    """The board on eda-agent's own solver."""
    from ..thermal import run as tr
    sp = job.spec
    board, stack = load_board(job)
    progress("solving the heat conduction", 0.2)
    try:
        report, _result, _used = tr.run(
            board, stack, powers=dict(sp["powers"]), packages=dict(sp.get("packages") or {}),
            ambient_c=float(sp.get("ambient_c", 25.0)),
            orientation=str(sp.get("orientation") or "horizontal"),
            airflow_ms=float(sp.get("airflow_ms") or 0.0),
            altitude_m=float(sp.get("altitude_m") or 0.0),
            cell_mils=float(sp.get("cell_mils") or 0.0))
    except (ValueError, MemoryError) as exc:
        raise EngineError(str(exc) or type(exc).__name__) from exc
    (folder / "thermal.json").write_text(json.dumps(report, indent=1, default=float),
                                         encoding="utf-8")
    parts = [{"ref": p["ref"], "board_c": p["t_pads_c"], "junction_c": p.get("t_junction_c"),
              "tj_max_c": p.get("tj_max_c")} for p in report["parts"] if p["power_w"] > 0]
    out = thermal_metrics(report["ambient_c"], report["t_max_c"], parts)
    out["files"] = {"report": "thermal.json"}
    out["notes"] = list(report["notes"])
    return out
