# SPDX-License-Identifier: Apache-2.0
"""Regenerate tests/fixtures/ltspice from an installed LTspice.

    python scripts/ltspice_fixtures.py --work F:\\temp\\ltspice-fixtures

Runs a set of small hand-written circuits, each once with binary and once
with ASCII waveform files, and keeps what LTspice wrote. The tests read
both, so the binary reader is checked against LTspice's own ASCII numbers.
The transient ASCII files hold more points: LTspice compresses a binary one.
No vendor models are used. LTspice writes the work folder's path into its
files, so choose one that names nobody.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

RC = "V1 in 0 {src}\nR1 in out {r}\nC1 out 0 1u\n"
PULSE = "PULSE(0 5 0 1u 1u 5m 10m)"

DECKS = {
    "tran": "* rc\n" + RC.format(src=PULSE, r="1k") +
            ".tran 0 5m 0 50u\n.meas tran vmax MAX V(out)\n"
            ".meas tran vavg AVG V(out) FROM 1m TO 2m\n"
            ".meas tran trise TRIG V(out) VAL=0.5 RISE=1 TARG V(out) VAL=4.5 RISE=1\n"
            ".meas tran vat FIND V(out) AT 1m\n.meas tran never WHEN V(out)=9\n",
    "tran_double": "* rc in double\n" + RC.format(src=PULSE, r="1k") +
                   ".options numdgt=15\n.tran 0 5m 0 50u\n",
    "tran_step": "* rc stepped\n" + RC.format(src=PULSE, r="{rr}") +
                 ".param rr=1k\n.step param rr list 500 1k 2k\n.tran 0 5m 0 50u\n"
                 ".meas tran vmax MAX V(out)\n"
                 ".meas tran trise TRIG V(out) VAL=0.5 RISE=1 TARG V(out) VAL=2.5 RISE=1\n",
    "tran_step2": "* rc stepped twice\nV1 in 0 {vv}\nR1 in out {rr}\nR2 out 0 1k\n"
                  "C1 out 0 1u ic=0\n.step param rr list 500 1k\n"
                  ".step param vv 3 5 1\n.tran 0 1m 0 50u uic\n.meas tran vmax MAX V(out)\n",
    "ac": "* rc ac\n" + RC.format(src="AC 1", r="1k") +
          ".ac dec 20 1 100k\n.meas ac g1k FIND V(out) AT 1k\n"
          ".meas ac f3db WHEN mag(V(out))=0.70710678\n",
    "ac_step": "* rc ac stepped\n" + RC.format(src="AC 1", r="{rr}") +
               ".step param rr list 1k 2k\n.ac dec 10 1 100k\n"
               ".meas ac g1k FIND V(out) AT 1k\n",
    "dc": "* divider\nV1 in 0 5\nR1 in out 1k\nR2 out 0 3k\n.dc V1 0 5 0.5\n",
    "dc_step": "* divider stepped\nV1 in 0 5\nR1 in out 1k\nR2 out 0 {rl}\n"
               ".step param rl list 1k 3k\n.dc V1 0 5 0.5\n",
    "op": "* divider op\nV1 in 0 5\nR1 in out 1k\nR2 out 0 3k\n.op\n",
    "op_step": "* divider op stepped\nV1 in 0 5\nR1 in out 1k\nR2 out 0 {rl}\n"
               ".step param rl 1k 3k 1k\n.op\n",
    "tf": "* divider tf\nV1 in 0 5\nR1 in out 1k\nR2 out 0 3k\n.tf V(out) V1\n",
    "noise": "* rc noise\n" + RC.format(src="AC 1", r="1k") +
             ".noise V(out) V1 dec 10 10 100k\n",
    "four": "* fourier\nV1 out 0 SINE(0 1 1k)\nR1 out 0 1k\n.tran 0 5m 0 5u\n.four 1k V(out)\n",
    "buck": "* open-loop synchronous buck, 12 V to 5 V, 1 A\n"
            "Vin in 0 12\nS1 in sw g 0 SWH\nS2 sw 0 gb 0 SWH\n"
            "Vg g 0 PULSE(0 5 0 5n 5n 822n 2u)\nVgb gb 0 PULSE(5 0 0 5n 5n 842n 2u)\n"
            "L1 sw out 10u Rser=20m\nC1 out 0 47u Rser=5m\nRload out 0 5\n"
            ".model SWH SW(Ron=20m Roff=10Meg Vt=2.5 Vh=0.5)\n"
            ".ic V(out)=4.9 I(L1)=1\n.tran 0 200u 0 50n\n"
            ".meas tran vavg AVG V(out) FROM 150u TO 200u\n"
            ".meas tran vpp PP V(out) FROM 150u TO 200u\n"
            ".meas tran irms RMS I(L1) FROM 150u TO 200u\n"
            ".meas tran pin AVG -V(in)*I(Vin) FROM 150u TO 200u\n"
            ".meas tran pout AVG V(out)*I(Rload) FROM 150u TO 200u\n",
    "bad_model": "* unknown model\nV1 in 0 5\nD1 in 0 NOSUCHDIODE\n.op\n",
    "bad_subckt": "* unknown subcircuit\nV1 in 0 5\nXU1 in 0 NOSUCHPART\n.op\n",
    "bad_syntax": "* missing value\nV1 in 0 5\nR1 in 0\n.op\n",
    "bad_loop": "* voltage loop\nV1 in 0 5\nV2 in 0 3\n.op\n",
    "warn_float": "* floating node\nV1 in 0 5\nR1 in 0 1k\nC1 in nc 1n\n.tran 1m\n",
}

#: Bias points, .MEAS tables and the larger ASCII files add nothing to a test.
NOT_KEPT = re.compile(r"\.op\.|\.log\.ascii|^(buck|four|warn_float)\.ascii\.raw$|"
                      r"^(four|warn_float|bad_\w+)\.binary\.raw$|"
                      r"^(?!tran\.)\w+\.ascii\.log$")

ASC = """Version 4
SHEET 1 880 680
WIRE 192 80 80 80
WIRE 80 112 80 80
WIRE 80 224 80 192
WIRE 320 80 272 80
WIRE 320 112 320 80
WIRE 320 224 320 176
FLAG 80 224 0
FLAG 320 224 0
FLAG 320 80 out
FLAG 80 80 in
SYMBOL voltage 80 96 R0
SYMATTR InstName V1
SYMATTR Value PULSE(0 5 0 1u 1u 5m 10m)
SYMBOL res 288 64 R90
SYMATTR InstName R1
SYMATTR Value {rr}
SYMBOL cap 304 112 R0
SYMATTR InstName C1
SYMATTR Value 1u
TEXT 80 280 Left 2 !.tran 0 5m 0 50u
TEXT 80 312 Left 2 !.param rr=1k
TEXT 80 344 Left 2 !.meas tran vmax MAX V(out)
"""


def call(exe: str, args: list[str], folder: Path, timeout: float = 60) -> dict:
    from eda_agent.engineering.ltspice import hidden_window_kwargs
    started = time.monotonic()
    proc = subprocess.Popen([exe, *args], cwd=str(folder), **hidden_window_kwargs())
    try:
        rc: object = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = "timeout"
    return {"args": [Path(a).name for a in args], "rc": rc,
            "seconds": round(time.monotonic() - started, 2),
            "files": {p.name: p.stat().st_size for p in sorted(folder.iterdir())}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "tests" / "fixtures" / "ltspice")
    options = parser.parse_args()
    from eda_agent.sim.ngspice import find_ltspice
    exe = find_ltspice()
    if not exe:
        print("LTspice not found")
        return 1
    work = options.work / time.strftime("run-%Y%m%d-%H%M%S")
    report: dict = {"program": Path(exe).name, "runs": {}}
    options.out.mkdir(parents=True, exist_ok=True)
    for name, deck in DECKS.items():
        for mode in ("binary", "ascii"):
            folder = work / name / mode
            folder.mkdir(parents=True)
            target = folder / f"{name}.net"
            target.write_text(deck + ".end\n", encoding="utf-8")
            args = ["-b", *(["-ascii"] if mode == "ascii" else []), str(target)]
            report["runs"][f"{name}/{mode}"] = call(exe, args, folder)
            for made in folder.iterdir():
                if made.suffix in (".raw", ".log"):
                    kept = options.out / f"{made.name[:-len(made.suffix)]}.{mode}{made.suffix}"
                    shutil.copy2(made, kept)
    for label, args in {"netlist": ["-netlist"], "batch": ["-b"],
                        "run_batch": ["-Run", "-b"]}.items():
        folder = work / f"asc {label}"
        folder.mkdir()
        target = folder / "rc filter.asc"
        target.write_text(ASC, encoding="utf-8")
        report["runs"][f"asc/{label}"] = call(exe, [*args, str(target)], folder)
        for made in folder.iterdir():
            if made.suffix in (".net", ".log"):
                shutil.copy2(made, options.out / f"asc_{label}{made.suffix}")
    folder = work / "fastaccess"
    folder.mkdir()
    for name in ("tran", "ac", "tran_step"):
        fast = folder / f"{name}.raw"
        shutil.copy2(work / name / "binary" / f"{name}.raw", fast)
        report["runs"][f"fastaccess/{name}"] = call(exe, ["-FastAccess", str(fast)], folder, 20)
        shutil.copy2(fast, options.out / f"{name}.fast.raw")
    people = re.compile(rb"U\0?s\0?e\0?r\0?s\0?\\", re.I)
    named = [p.name for p in options.out.iterdir() if people.search(p.read_bytes())]
    for made in options.out.iterdir():
        if NOT_KEPT.search(made.name):
            made.unlink()
    print(json.dumps(report, indent=1))
    print("files naming a user folder (must be none):", named)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
