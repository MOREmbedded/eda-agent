# SPDX-License-Identifier: Apache-2.0
"""A stand-in for ``altium-cruncher``: it writes down how it was called and
what it could read, as its one output file. ``FAKE_ACR`` picks a case: ""
answers, ``fail`` ends with an error, ``empty`` writes nothing, ``slow``
takes a while. Like the real program it leaves a file beside its input."""
import json
import os
import sys
import time
from pathlib import Path


def main(argv):
    if argv == ["--version"]:
        print("altium-cruncher 1.2.3")
        return 0
    mode = os.environ.get("FAKE_ACR", "")
    source, out = Path(argv[1]), Path(argv[argv.index("-o") + 1])
    print("INFO reading", source.name, file=sys.stderr)
    if mode == "slow":
        time.sleep(3)
    (source.parent / "settings.beside.input").write_text("{}")
    if mode == "fail":
        print("ERROR PcbDoc: unknown record 77", file=sys.stderr)
        return 3
    if mode == "empty":
        return 0
    root = source.parent
    while root.name != "source":
        root = root.parent
    if not out.suffix:
        out = out / "deep" / "out.json"
        out.parent.mkdir(parents=True)
    out.write_text(json.dumps({
        "argv": argv, "read": sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                                     if p.is_file() and p.name != "settings.beside.input")}))
    return 0


sys.exit(main(sys.argv[1:]))
