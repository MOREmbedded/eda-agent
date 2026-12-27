# SPDX-License-Identifier: Apache-2.0
"""Values, node names, parameter changes and what reaches LTspice."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from eda_agent.engineering import ltspice
from eda_agent.engineering.config import LTspicePolicy
from eda_agent.engineering.errors import NotFound, ValidationFailed
from eda_agent.engineering.ltspice_deck import prepare_deck
from eda_agent.engineering.spice_netlist import build_deck
from eda_agent.engineering.spice_values import not_fitted, read_value, to_spice
from eda_agent.sim import ltspice_compare

FILES = Path(__file__).parent / "fixtures" / "ltspice"


@pytest.mark.parametrize("element, text, value", [
    ("R", "1M", 1e6), ("R", "10m", 10e-3), ("R", "1Meg", 1e6), ("R", "1M5", 1.5e6),
    ("R", "4K7", 4700), ("R", "2R2", 2.2), ("R", "0R005", 5e-3), ("R", "R005", 5e-3),
    ("R", "5m\u03a9", 5e-3), ("R", "10 kOhm", 1e4), ("R", "10k 1%", 1e4),
    ("R", "RES 10K 0402 1%", 1e4), ("R", "4,7k", 4700), ("R", "0R", 0),
    ("C", "100nF 50V X7R 0402", 100e-9), ("C", "1F", 1), ("C", "0.1F", 0.1),
    ("C", "4.7\u00b5F", 4.7e-6), ("C", "4.7\u03bcF", 4.7e-6), ("C", "4n7", 4.7e-9),
    ("C", "10uF/50V", 10e-6), ("C", "2.2mF", 2.2e-3), ("C", "CAP CER 10UF 25V 0805", 10e-6),
    ("L", "2.2uH 3A", 2.2e-6), ("L", "4u7", 4.7e-6), ("L", "1mH", 1e-3)])
def test_a_schematic_value_means_what_the_schematic_means(element, text, value):
    assert read_value(text, element) == pytest.approx(value, rel=1e-9)


@pytest.mark.parametrize("element, text", [
    ("R", "600R@100MHz"), ("R", "1,000"), ("R", "ABC"), ("R", ""), ("C", "100"),
    ("C", "GRM188R71H104KA93D"), ("R", "-5")])
def test_a_value_nobody_can_be_sure_of_is_refused(element, text):
    spice, problem = to_spice(text, element)
    assert spice == "" and problem


def test_not_fitted():
    assert not_fitted("10k DNP") and not_fitted("NF") and not_fitted("", "Not fitted")
    assert not not_fitted("100 NF") and not not_fitted("10k")


def _parts(*rows):
    comps, conn = [], {}
    for designator, prefix, value, *nets in rows:
        comps.append({"designator": designator, "suggested_prefix": prefix,
                      "suggested_value": value})
        conn[designator] = [{"pin_number": str(n), "net": net}
                            for n, net in enumerate(nets, 1)]
    return comps, conn


def test_a_megohm_does_not_reach_spice_as_a_milliohm():
    out = build_deck(*_parts(("R1", "R", "1M", "A", "GND")), analysis="op")
    assert "R1 A 0 1Meg" in out.deck
    assert out.value_readings == {"R1": {"sheet": "1M", "deck": "1Meg"}}


def test_two_nets_never_become_one_node():
    nets = ["USB_D+", "USB_D-", "+5V", "-5V", "out", "OUT", "A/B", "A_B", "GND"]
    rows = [(f"R{n}", "R", "1k", net, "AGND") for n, net in enumerate(nets, 1)]
    out = build_deck(*_parts(*rows), analysis="op", ground_net="AGND")
    nodes = [ln.split()[1].lower() for ln in out.deck.splitlines() if ln.startswith("R")]
    assert len(set(nodes)) == len(nets)
    assert "gnd" not in nodes and "0" not in nodes       # LTspice's own names for node 0
    assert out.net_renames["USB_D+"] == "USB_DP" and out.net_renames["USB_D-"] == "USB_DN"
    assert "A_B" not in out.net_renames


def test_a_part_marked_not_fitted_is_left_out_and_a_bad_value_refuses():
    rows = [("R1", "R", "1k", "A", "GND"), ("R2", "R", "10k DNP", "A", "GND")]
    out = build_deck(*_parts(*rows), analysis="op")
    assert out.ok and out.emitted == ["R1"] and "not fitted" in out.skipped[0]["why"]
    rows.append(("C1", "C", "see note", "A", "GND"))
    out = build_deck(*_parts(*rows), analysis="op")
    assert not out.ok and out.value_problems[0]["designator"] == "C1"
    assert build_deck(*_parts(*rows), analysis="op", on_missing_model="placeholder").ok


def test_comparing_reads_each_side_in_its_own_language():
    circuit = ltspice_compare.parse_netlist("* t\nR1 a 0 1Meg\nC1 a 0 4.7\u00b5\n")
    sheet = [{"designator": "R1", "value": "1M", "pins": [
                 {"pin_number": "1", "net": "A"}, {"pin_number": "2", "net": "GND"}]},
             {"designator": "C1", "value": "4u7", "pins": [
                 {"pin_number": "1", "net": "A"}, {"pin_number": "2", "net": "GND"}]}]
    assert ltspice_compare.compare(circuit, sheet)["value_differences"] == []


DECK = ("* t\nV1 in 0 PULSE(0 5 0\n+ 1u 1u)\nR1 in out {rr}\nC1 out 0 1\u00b5 Rser=5m\n"
        ".param rr = 1k tau={rr*1u}\n.subckt s a b\n.param rr=7\nR1 a b 9\n.ends\n.tran 1m\n.end\n")


def test_changes_reach_the_parameter_or_the_part():
    text, _ = prepare_deck(DECK, changes={"rr": "2k", "C1": "2.2\u00b5", "V1": "12"})
    lines = text.splitlines()
    assert ".param rr=2k tau={rr*1u}" in lines
    assert "C1 out 0 2.2u Rser=5m" in lines
    assert "V1 in 0 12" in lines and "*+ 1u 1u)" in lines
    assert ".param rr=7" in lines and "R1 a b 9" in lines        # inside a model: untouched
    assert "\u00b5" not in text


def test_sweeps_extra_lines_and_full_waveforms():
    text, _ = prepare_deck(DECK, sweep={"rr": [100, "1k"], "C1": ["1u", "2u"]},
                           directives=[".meas tran m MAX V(out)"])
    assert ".step param rr list 100 1k" in text
    assert "C1 out 0 {sweep_C1} Rser=5m" in text
    assert ".step param sweep_C1 list 1u 2u" in text
    assert text.count("plotwinsize=0") == 1
    assert text.rstrip().endswith(".end") and text.count("\n.end\n") == 1


@pytest.mark.parametrize("bad", [
    {"changes": {"nosuch": "1"}}, {"changes": {"rr": "1\n.ferret x"}},
    {"changes": {"r r": "1"}}, {"sweep": {"rr": []}}, {"sweep": {"rr": ["1 2"]}},
    {"sweep": {"rr": list(range(1001))}}, {"directives": ["R9 a 0 1"]},
    {"directives": [".op\n.ferret x"]},
    {"sweep": {"rr": [1], "C1": [1], "R1": [1], "V1": [1]}}])
def test_a_change_that_cannot_take_effect_is_refused(bad):
    with pytest.raises(ValidationFailed):
        prepare_deck(DECK, **bad)


def test_a_first_line_that_is_a_part_is_not_lost():
    text, notes = prepare_deck("V1 in 0 5\nR1 in 0 1k\n.op\n")
    assert text.splitlines()[:2] == ["* eda-agent run", "V1 in 0 5"] and notes
    text, notes = prepare_deck("RC filter, second try\nV1 in 0 5\n.op\n")
    assert text.startswith("RC filter") and not notes


class _Proc:
    def wait(self, timeout=None):
        return 0


def _runner(tmp_path, log="tran_step"):
    """LTspice replaced by a program that leaves real output behind."""
    calls = []

    def popen(argv, cwd, **kw):
        calls.append(argv)
        deck = Path(argv[-1])
        if "-netlist" in argv:
            shutil.copy(FILES / "asc_netlist.net", deck.with_suffix(".net"))
        else:
            for kind in ("raw", "log", "log.raw"):
                name = f"{log}.log.binary.raw" if kind == "log.raw" else f"{log}.binary.{kind}"
                shutil.copy(FILES / name, deck.with_suffix("." + kind))
        return _Proc()
    policy = LTspicePolicy("LTspice.exe", tmp_path / "runs", model_roots=(tmp_path / "my lib",))
    return ltspice.LTspiceRunner(policy, popen=popen), calls


def test_a_schematic_is_netlisted_changed_and_run_without_touching_it(tmp_path):
    source = tmp_path / "mine" / "rc filter.asc"
    source.parent.mkdir()
    source.write_text("Version 4\n")
    runner, calls = _runner(tmp_path)
    out = runner.run("p", source_file=source, sweep={"rr": [500, "1k", "2k"]})
    assert out["ok"], out
    assert "-netlist" in calls[0] and calls[1][1] == "-b" and calls[1][-1].endswith("deck.cir")
    deck = (Path(out["run_folder"]) / "deck.cir").read_text(encoding="utf-8")
    assert "C1 out 0 1u" in deck and ".step param rr list 500 1k 2k" in deck
    assert [p.name for p in source.parent.iterdir()] == ["rc filter.asc"]
    assert out["waveforms"]["steps"] == 3 and "V(out)" in out["waveforms"]["traces"]


def test_a_stepped_run_opens_its_waveforms_and_not_the_measurement_table(tmp_path):
    """deck.log.raw sorts before deck.raw, and was read in its place."""
    runner, _ = _runner(tmp_path)
    run_id = runner.run("p", netlist_text=DECK)["run_id"]
    path, raw = runner.open_raw("p", run_id)
    assert path.name == "deck.raw" and raw.steps == 3
    assert runner.get_trace("p", run_id, "V(out)")["steps"] == 3
    assert len(runner.step_values("p", run_id)) == 3
    with pytest.raises(NotFound):
        runner.open_raw("p", "run_" + "0" * 16)


def test_libraries_with_spaces_and_shares(tmp_path):
    lib = tmp_path / "my lib"
    lib.mkdir()
    (lib / "a.lib").write_text("")
    assert ltspice.check_netlist(f".lib {lib / 'a.lib'}\n", tmp_path / "run", (lib,))
    with pytest.raises(ValidationFailed):
        ltspice.check_netlist(f".lib {tmp_path / 'other' / 'a.lib'}\n", tmp_path / "run", (lib,))
    for share in (r"\\host\x\a.lib", "//host/x/a.lib"):
        with pytest.raises(ValidationFailed) as refused:
            ltspice.check_netlist(f'.include "{share}"\n', tmp_path, (lib,))
        assert "share" in str(refused.value.details)


def test_a_path_on_a_continuation_line_is_checked_too(tmp_path):
    with pytest.raises(ValidationFailed):
        ltspice.check_netlist("* t\n.include\n+ /etc/passwd\n", tmp_path, ())


def test_a_model_in_a_folder_below_the_circuit_comes_along(tmp_path):
    home = tmp_path / "c"
    (home / "models").mkdir(parents=True)
    (home / "models" / "x.lib").write_text(".subckt x a\n.ends\n")
    (home / "c.net").write_text("* t\n.lib models/x.lib\n.op\n")
    (tmp_path / "run").mkdir()
    ltspice.copy_with_references(home / "c.net", tmp_path / "run")
    assert (tmp_path / "run" / "models" / "x.lib").is_file()
