# SPDX-License-Identifier: Apache-2.0
"""A stand-in for the command lines of FYPA (``check``) and FYTA (``run``).

It contains no code of either: it answers with the JSON keys their
documented output has, computed from the arguments it was given, so the
tests can drive both engines without the programs. ``FAKE_SOLVER`` picks a
case: "" solves what was asked, ``annotated`` adds the loads a board's own
parameters would, ``other-rail`` loads a second rail, ``fail`` stops with
an error, ``late`` stops with one after it answered, ``silent`` prints nothing. Its arguments go to ``fake_argv.json``."""
from __future__ import annotations

import json
import os
import sys


def opt(argv, name, many=False):
    vals = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == name]
    return vals if many else (vals[-1] if vals else "")


def check(argv, mode):
    with open(opt(argv, "--pdn-json"), encoding="utf-8") as fh:
        rail = json.load(fh)["rails"][0]
    volts = rail["voltage"]["nominal"]

    def load(ref, amps):
        return {"label": ref, "current_a": amps, "drop_v": 0.011 * amps,
                "return_drop_v": 0.001 * amps, "v_load": volts - 0.011 * amps}
    loads = [load(x["refdes"], x["current"]["amps"]) for x in rail["loads"]]
    if mode == "annotated":
        loads.append(load("U99", 2.0))
    rails = [{"name": rail["name"], "members": [rail["name"]], "loads": loads,
              "loss_w": sum(0.010 * x["current_a"] ** 2 for x in loads)},
             {"name": "GND", "members": ["GND"], "loads": [], "loss_w": 0.0}]
    if mode == "other-rail":
        rails.append({"name": "+1V8", "members": ["+1V8"], "loads": [load("U7", 1.0)],
                      "loss_w": 0.01})
    with open(opt(argv, "-o"), "w", encoding="utf-8") as fh:
        json.dump({"fypa_version": "v0.0", "solve_quality": opt(argv, "--quality"),
                   "rails": rails, "self_check": {"status": "ok", "reason": ""},
                   "messages": []}, fh)


def run(argv, mode):
    powers = dict(p.split("=") for p in opt(argv, "--power", many=True))
    ambient = float(opt(argv, "--ambient"))
    parts = [{"designator": k, "power_w": float(v), "t_board_c": ambient + 10 * float(v),
              "t_junction_c": ambient + 12 * float(v), "tj_max_c": 125.0}
             for k, v in powers.items()]
    if mode == "annotated":
        parts.append({"designator": "U99", "power_w": 2.0, "t_board_c": 50.0,
                      "t_junction_c": None, "tj_max_c": None})
    print(json.dumps({"fyta_version": "0.0", "air_model": "correlations", "ambient_c": ambient,
                      "power_w": sum(p["power_w"] for p in parts), "parts": parts,
                      "layers": [{"name": "Top", "t_max_c": max(p["t_board_c"] for p in parts)}],
                      "solver": {"converged": True, "iterations": 4}, "assumptions": ["still air"]}))


def main(argv):
    with open("fake_argv.json", "w", encoding="utf-8") as fh:
        json.dump(argv, fh)
    mode = os.environ.get("FAKE_SOLVER", "")
    print("INFO reading the board", file=sys.stderr)
    if mode == "fail":
        print("ERROR no copper on the board", file=sys.stderr)
        return 1
    if mode == "silent":
        return 0
    {"check": check, "run": run}[argv[0]](argv, mode)
    if mode == "late":
        print("ERROR the matrix is singular", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
