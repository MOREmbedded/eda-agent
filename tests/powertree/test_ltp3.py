# SPDX-License-Identifier: Apache-2.0
"""LTpowerPlanner III files: read with the program's defaults, and written
so that every wire meets a terminal or another wire where it says it does."""

import re

import pytest

from eda_agent.powertree import TreeError, load_tree, solve_tree
from eda_agent.powertree.ltp3 import _blocks, read_ltp3, write_ltp3
from eda_agent.powertree.solve import solve_case

from .trees import hub, simple


def _wire(n, net, start, end):
    return (f"<Wire> {n}, {net}\n\tSTermPID: {start}\n\tSTermTyp: Output\n\tSTermNum: 1\n"
            f"\tETermPID: {end}\n\tETermTyp: Input\n\tETermNum: 1\n\tPoints  : (0,0)(1,0)\n")


def _file(tmp_path, body, name="t.ltp3"):
    f = tmp_path / name
    f.write_bytes(("<Vers> 3.6.8\n<Tabs> 1, #FFFDF5E6, New Tab 1\n"
                   "<Summ> 0, 0, 24, #FF000000, #00FFFFFF\n" + body)
                  .replace("\n", "\r\n").encode("utf-8"))
    return f


def _totals(path, tab=None):
    t = solve_tree(load_tree(read_ltp3(path, tab)["tree"]))["modes"]["nominal"]["totals"]
    return t["p_in"], t["p_loads"], t["eff_pct"]


POWER5 = "<BPrt> Power, 1, 0, 0, In\n<Term> Output, 1\n\tVout    : 5\n"


# The three figures are what the program's own Calculate shows for these
# circuits, as published by the ltp3-mcp project (docs/ORACLES.md there).
def test_an_ldo_as_the_program_calculates_it(tmp_path):
    f = _file(tmp_path, POWER5 + "<BPrt> LDO, 2, 0, 0, U1\n<Term> Input, 1\n<Term> Output, 1\n"
              "\tVout    : 3.3\n<BPrt> Load, 3, 0, 0, L\n<Term> Input, 1\n\tIpeak   : 1\n"
              + _wire(4, 5, 1, 2) + _wire(6, 7, 2, 3))
    assert _totals(f) == pytest.approx((5, 3.3, 66))


def test_a_cascade_with_left_out_defaults_as_the_program_calculates_it(tmp_path):
    f = _file(tmp_path, "<BPrt> Power, 1, 0, 0, In\n<Term> Output, 1\n"
              "<BPrt> Converter, 2, 0, 0, A\n<Term> Input, 1\n<Term> Output, 1\n\tVout    : 5\n"
              "<BPrt> Converter, 3, 0, 0, B\n<Term> Input, 1\n<Term> Output, 1\n\tVout    : 1\n"
              "\tNomEff  : 80\n<BPrt> Load, 4, 0, 0, L\n<Term> Input, 1\n\tInom    : 2000\n"
              "\tInomU   : -3\n\tLoadType: False\n"
              + _wire(5, 6, 1, 2) + _wire(7, 8, 2, 3) + _wire(9, 10, 3, 4))
    assert _totals(f) == pytest.approx((2.78, 2, 72), abs=0.005)


def test_a_resistor_as_the_program_calculates_it(tmp_path):
    f = _file(tmp_path, POWER5 + "<BPrt> Resistor, 2, 0, 0, R\n\tResstnce: 0.5\n<Term> Input, 1\n"
              "<Term> Output, 1\n<BPrt> Load, 3, 0, 0, L\n<Term> Input, 1\n\tIpeak   : 2\n"
              + _wire(4, 5, 1, 2) + _wire(6, 7, 2, 3))
    assert _totals(f) == pytest.approx((10, 8, 80))


def test_same_named_net_labels_join_and_unwired_parts_are_left_out(tmp_path):
    label = "<BPrt> Net, {0}, 0, 0, RAIL\n<Term> Aux, 1\n"
    tap = ("<Wire> {0}, {1}\n\tSTermPID: {2}\n\tSTermTyp: {3}\n\tSTermNum: 1\n\tETermPID: {4}\n"
           "\tETermTyp: Aux\n\tETermNum: 1\n\tPoints  : (0,0)(1,0)\n")
    f = _file(tmp_path, POWER5 + label.format(2) + label.format(3)
              + "<BPrt> Load, 4, 0, 0, L\n<Term> Input, 1\n\tIpeak   : 1\n"
              "<BPrt> LDO, 5, 0, 0, Loose\n<Term> Input, 1\n<Term> Output, 1\n"
              + tap.format(6, 7, 1, "Output", 2) + tap.format(8, 9, 4, "Input", 3))
    got = read_ltp3(f)
    assert [p["id"] for p in got["tree"]["parts"]] == ["In", "L"]
    assert got["tree"]["parts"][1]["from"] == "RAIL"
    assert any(n.startswith("Loose") for n in got["notes"])


def test_two_outputs_on_one_net_are_refused(tmp_path):
    f = _file(tmp_path, POWER5 + "<BPrt> Power, 2, 0, 0, Also\n<Term> Output, 1\n"
              "<BPrt> Load, 3, 0, 0, L\n<Term> Input, 1\n" + _wire(4, 5, 1, 3) + _wire(6, 5, 2, 3))
    with pytest.raises(TreeError, match="Also, In"):
        read_ltp3(f)


def test_not_a_project_file(tmp_path):
    f = tmp_path / "x.ltp3"
    f.write_text("hello", encoding="utf-8")
    with pytest.raises(TreeError, match="not an LTpowerPlanner"):
        read_ltp3(f)


@pytest.mark.parametrize("make", [hub, lambda: simple(
    {"id": "PMIC", "kind": "converter", "from": "VIN", "outputs": [
        {"rail": "A", "v_out": 5, "eff": 90}, {"rail": "B", "v_out": 3.3, "eff": 85},
        {"rail": "N", "v_out": -5, "eff": 80}]},
    {"id": "L1", "kind": "load", "from": "A", "i": 1}, {"id": "L2", "kind": "load", "from": "A",
                                                       "i": 2},
    {"id": "L3", "kind": "load", "from": "B", "i": 0.5}, {"id": "L4", "kind": "load", "from": "N",
                                                         "i": 0.1})])
def test_what_is_written_reads_back_to_the_same_power(tmp_path, make):
    tree = load_tree(make())
    f = tmp_path / "out.ltp3"
    done = write_ltp3(tree, f)
    assert done["tabs"] == [f"{m} {k}" for m in tree.modes for k in ("typical", "maximum")]
    for mode in tree.modes:
        want = solve_tree(tree)["modes"][mode]["totals"]["p_in"]
        assert _totals(f, f"{mode} typical")[0] == pytest.approx(want, rel=1e-6)
        # In the maximum tab the program uses the peak currents.
        back = load_tree(read_ltp3(f, f"{mode} maximum")["tree"])
        ours, theirs = solve_case(tree, mode, "peak"), solve_case(back, "nominal", "peak")
        rail = tree.parts[0].rails[0]
        assert theirs["i"][back.parts[0].rails[0]] == pytest.approx(ours["i"][rail], rel=1e-6)


def test_every_wire_ends_where_it_says(tmp_path):
    f = tmp_path / "out.ltp3"
    write_ltp3(load_tree(hub()), f)
    raw = f.read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n")
    ends = 0
    for tab in raw.decode("utf-8").split("<Tabs>")[1:]:
        blocks = _blocks("<Tabs>" + tab)
        # The load radio: nominal current in a typical tab, peak otherwise.
        radio = {b["keys"].get("LoadType") for b in blocks if "Ipeak" in b["keys"]}
        assert radio == {"False" if "typical" in blocks[0]["args"] else None}
        spot, ids, wires, part = {}, [], {}, None
        for b in blocks:
            args = b["args"].split(", ")
            if b["tag"] == "BPrt":
                x, y = int(args[2]), int(args[3])
                w, h = int(b["keys"]["Width"]), int(b["keys"]["Height"])
                part = (args[1], x, y, w, h)
                assert x % 5 == y % 5 == 0
                ids.append(args[1])
            elif b["tag"] == "Term":
                pid, x, y, w, h = part
                k = int(args[1])
                spot[(pid, args[0], args[1])] = (x + (w if args[0] == "Output" else 0),
                                                 y + h * (2 * k - 1) // (2 * (h // 60))
                                                 if args[0] == "Output" else y + h // 2)
            elif b["tag"] == "Wire":
                ids.append(args[0])
                points = [tuple(map(int, p)) for p in
                          re.findall(r"\((-?\d+),(-?\d+)\)", b["keys"]["Points"])]
                assert all(p[0] == q[0] or p[1] == q[1] for p, q in zip(points, points[1:]))
                wires[args[0]] = (args[1], points, b["keys"])
        assert len(set(ids)) == len(ids) and not {n for n, _, _ in wires.values()} & set(ids)
        for wid, (net, points, keys) in wires.items():
            for end, at in (("S", points[0]), ("E", points[-1])):
                pid, links = keys.get(f"{end}TermPID"), keys.get(f"{end}Wires")
                assert pid or links
                ends += 1
                if pid:
                    assert spot[(pid, keys[f"{end}TermTyp"], keys[f"{end}TermNum"])] == at
                meet = {o for o, (o_net, o_points, _) in wires.items()
                        if o != wid and o_net == net and at in (o_points[0], o_points[-1])}
                assert set(links.split(", ") if links else []) == meet
    assert ends > 40
