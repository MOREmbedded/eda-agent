# SPDX-License-Identifier: Apache-2.0
"""Reading and measuring waveforms, against files LTspice XVII wrote.

tests/fixtures/ltspice comes from scripts/ltspice_fixtures.py. LTspice's own
.MEAS results in the logs are the reference for the numbers here.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

from eda_agent.engineering import ltspice, ltspice_measure, ltspice_plot
from eda_agent.engineering.errors import NotFound, ValidationFailed
from eda_agent.engineering.ltspice_raw import evaluate, parse_raw_ascii, read_raw

FILES = Path(__file__).parent / "fixtures" / "ltspice"


def _raw(name):
    return read_raw(FILES / f"{name}.raw")


def _log(name):
    return ltspice.parse_log(ltspice.read_text_auto(FILES / f"{name}.log"))


@pytest.mark.parametrize("name", ["ac", "ac_step", "dc", "dc_step", "op", "op_step",
                                  "noise", "tf"])
def test_a_binary_file_holds_the_numbers_of_the_ascii_one(name):
    binary, text = _raw(f"{name}.binary"), _raw(f"{name}.ascii")
    assert binary.variables == text.variables
    assert binary.points == text.points > 0
    assert binary.bounds == text.bounds
    assert not binary.truncated
    for n in range(len(binary.variables)):
        np.testing.assert_allclose(binary.values[n], text.values[n], rtol=1e-6, atol=1e-30)


@pytest.mark.parametrize("name", ["tran", "tran_double", "tran_step", "tran_step2"])
def test_a_binary_transient_follows_the_ascii_one(name):
    """LTspice compresses the binary file, so the points differ, the curve does not."""
    binary, text = _raw(f"{name}.binary"), _raw(f"{name}.ascii")
    assert binary.steps == text.steps
    for (a, b), (c, d) in zip(binary.bounds, text.bounds):
        assert np.all(np.diff(binary.axis[a:b]) >= 0)
        curve = np.interp(text.axis[c:d], binary.axis[a:b], evaluate(binary, "V(out)")[a:b])
        np.testing.assert_allclose(curve, evaluate(text, "V(out)")[c:d], atol=0.02)


def test_a_fast_access_file_reads_the_same():
    for name in ("tran", "tran_step"):
        fast, plain = _raw(f"{name}.fast"), _raw(f"{name}.binary")
        assert "fastaccess" in fast.flags
        assert fast.bounds == plain.bounds
        for n in range(len(plain.variables)):
            np.testing.assert_array_equal(fast.values[n], plain.values[n])


@pytest.mark.parametrize("name, steps", [("tran", 1), ("tran_step", 3), ("tran_step2", 6),
                                         ("ac_step", 2), ("dc_step", 2), ("op_step", 3)])
def test_every_step_is_found(name, steps):
    assert _raw(f"{name}.binary").steps == steps
    if steps > 1 and name != "op_step":
        logged = _log(f"{name}.binary")["steps"]
        assert len(logged) == steps


@pytest.mark.parametrize("measurement, trace, number", [
    ("vavg", "V(out)", "average"), ("vpp", "V(out)", "peak_to_peak"),
    ("irms", "I(L1)", "rms"), ("pin", "-V(in)*I(Vin)", "average"),
    ("pout", "V(out)*I(Rload)", "average")])
def test_a_switching_converter_measures_as_ltspice_measures_it(measurement, trace, number):
    ours = ltspice_measure.measure(_raw("buck.binary"), trace, 150e-6, 200e-6)[0][number]
    theirs = _log("buck.binary")["measurements"][measurement]["value"]
    assert ours == pytest.approx(theirs, rel=1e-3)


def test_stepped_measurements_agree_with_ltspice_step_by_step():
    rows = ltspice_measure.measure(_raw("tran_step.binary"), "V(out)")
    theirs = _log("tran_step.binary")["measurements"]["vmax"]["values"]
    assert [r["max"] for r in rows] == pytest.approx([t["value"] for t in theirs], rel=1e-4)
    worst = ltspice_measure.worst_case(rows)
    assert worst["highest_max"]["step"] == 1


def test_the_average_is_over_time_and_not_over_samples():
    x = np.array([0, 1.0, 1.001, 1.002, 1.003, 1.004, 2.0])
    y = np.array([0, 0, 1, 1, 1, 0, 0.0])
    numbers = ltspice_measure.time_numbers(x, y)
    assert numbers["average"] == pytest.approx(0.0015)
    assert numbers["rms"] == pytest.approx(np.sqrt((0.002 + 2 * 0.001 / 3) / 2))


def test_step_response_of_an_rc():
    t = np.linspace(0, 20e-3, 20001)
    r = ltspice_measure.step_response(t, 5 * (1 - np.exp(-t / 1e-3)))
    assert r["rise_time_10_90"] == pytest.approx(1e-3 * np.log(9), rel=1e-3)
    assert r["settling_time"] == pytest.approx(1e-3 * np.log(50), rel=1e-3)
    assert r["overshoot_percent"] < 0.01


def test_overshoot_frequency_and_duty():
    t = np.linspace(0, 10, 100001)
    y = 1 - np.exp(-t) * np.cos(5 * t)
    r = ltspice_measure.step_response(t, y)
    assert r["overshoot_percent"] == pytest.approx(100 * (y.max() - 1), rel=0.01)
    square = np.where((t % 1.0) < 0.3, 5.0, 0.0)
    n = ltspice_measure.time_numbers(t, square)
    assert n["frequency"] == pytest.approx(1.0, rel=1e-3)
    assert n["duty"] == pytest.approx(0.3, abs=1e-3)


def test_bandwidth_and_margins():
    row = ltspice_measure.measure(_raw("ac.binary"), "V(out)")[0]
    assert row["f_3db_high"] == pytest.approx(
        _log("ac.binary")["measurements"]["f3db"]["at"], rel=2e-3)
    assert row["f_3db_low"] is None
    f = np.logspace(0, 7, 2001)
    gain = 1000 / ((1 + 1j * f / 100) * (1 + 1j * f / 1e5))
    loop = ltspice_measure.frequency_numbers(f, gain, loop_gain=True)["loop"]
    assert loop["crossover_hz"] == pytest.approx(7.86e4, rel=0.01)
    assert loop["phase_margin_deg"] == pytest.approx(51.9, abs=0.5)


def test_expressions():
    raw = _raw("ac.binary")
    np.testing.assert_allclose(evaluate(raw, "V(in,out)"),
                               evaluate(raw, "v(IN) - v(OUT)"))
    np.testing.assert_allclose(evaluate(raw, "db(V(out)/V(in))"),
                               20 * np.log10(np.abs(evaluate(raw, "V(out)"))))
    tran = _raw("tran.binary")
    np.testing.assert_allclose(evaluate(tran, "2*(V(in)-V(out))/1k"),
                               2 * evaluate(tran, "V(in,out)") / 1000)
    np.testing.assert_allclose(evaluate(tran, "-V(out)**2"), -evaluate(tran, "V(out)") ** 2)


@pytest.mark.parametrize("text", ["", "V(out", "V(out)*", "__import__('os')", "1k V(out)",
                                  "V(out)**V(in)", "(" * 100 + "1" + ")" * 100, "nosuch"])
def test_an_expression_that_makes_no_sense_is_refused(text):
    with pytest.raises((ValidationFailed, NotFound)):
        evaluate(_raw("tran.binary"), text)


def test_a_run_cut_short_is_read_and_says_so(tmp_path):
    whole = (FILES / "buck.binary.raw").read_bytes()
    (tmp_path / "cut.raw").write_bytes(whole[:len(whole) // 2])
    raw = read_raw(tmp_path / "cut.raw")
    assert raw.truncated and 1000 < raw.points < 5144
    np.testing.assert_array_equal(raw.axis, _raw("buck.binary").axis[:raw.points])


def test_files_that_are_not_waveforms_are_refused(tmp_path):
    (tmp_path / "x.raw").write_bytes(b"hello\n" * 50)
    with pytest.raises(ValidationFailed):
        read_raw(tmp_path / "x.raw")
    with pytest.raises(ValidationFailed):
        parse_raw_ascii("Title: x\nBinary:\n")


def test_thinning_keeps_a_single_sample_spike():
    y = np.zeros(100_000)
    y[54_321] = 9.0
    keep = ltspice_measure.thin(y, 200)
    assert len(keep) <= 200 and 54_321 in keep


def test_a_step_can_be_read_alone():
    raw = _raw("tran_step.binary")
    out = ltspice.trace(raw, "V(out)", 50, step=3, start=1e-3, stop=2e-3)
    assert out["points_returned"] <= 50
    assert out["x"][0] == pytest.approx(1e-3) and out["x"][-1] == pytest.approx(2e-3)
    with pytest.raises(ValidationFailed):
        ltspice.trace(raw, "V(out)", step=4)


def test_the_log_gives_ac_results_failures_and_steps():
    ac = _log("ac.binary")["measurements"]
    assert ac["g1k"]["db"] == pytest.approx(-16.0722)
    assert ac["g1k"]["phase_deg"] == pytest.approx(-80.9569)
    assert _log("ac_step.binary")["measurements"]["g1k"]["values"][1]["db"] == \
        pytest.approx(-22.0116)
    assert _log("tran.binary")["measurements_failed"] == ["never"]
    assert _log("tran_step2.binary")["steps"][1] == {"rr": "1000", "vv": "3"}


@pytest.mark.parametrize("name, words", [
    ("bad_model", "nosuchdiode"), ("bad_subckt", "nosuchpart"),
    ("bad_syntax", "Missing resistance"), ("bad_loop", "over-defined")])
def test_every_failure_is_reported_once_with_its_cause(name, words):
    errors = _log(f"{name}.binary")["errors"]
    assert len(errors) == 1 and words in errors[0]


def test_a_title_is_not_an_error():
    assert ltspice.parse_log("Circuit: * error amplifier, failed prototype\n")["errors"] == []
    from eda_agent.sim import deck_runner
    assert deck_runner.parse_log("Circuit: * error amplifier\n")["errors"] == []


def test_a_micro_sign_in_ltspices_netlist_survives():
    assert "C1 out 0 1\u00b5" in ltspice.read_text_auto(FILES / "asc_netlist.net")


@pytest.mark.parametrize("name, traces, panels", [
    ("buck", ["V(out)", "I(L1)", "-V(in)*I(Vin)"], ["Voltage", "Current", "-V(in)*I(Vin)"]),
    ("ac_step", ["V(out)"], ["Gain", "Phase"]), ("dc", ["V(out)"], ["Voltage"])])
def test_plots(tmp_path, name, traces, panels):
    from PIL import Image
    out = ltspice_plot.draw(_raw(f"{name}.binary"), traces, tmp_path / "p.png")
    assert out["panels"] == panels
    with Image.open(tmp_path / "p.png") as image:
        assert image.size == (out["width"], out["height"])
        assert image.convert("RGB").getcolors(1 << 24)[0][0] < image.width * image.height


def test_a_plot_says_what_it_left_out(tmp_path):
    out = ltspice_plot.draw(_raw("tran_step2.binary"), ["V(out)", "V(in)"], tmp_path / "p.png")
    assert out["lines_drawn"] == 8 and out["lines_left_out"] == 4


def test_the_tools_read_a_raw_file_saved_by_the_ltspice_window(monkeypatch, tmp_path):
    from mcp.server.fastmcp import FastMCP

    from eda_agent.tools.engineering import register_engineering_tools
    monkeypatch.setenv("EDA_AGENT_LTSPICE_RUNS", str(tmp_path))
    mcp = FastMCP("t")
    register_engineering_tools(mcp)

    def call(name, **kw):
        return asyncio.run(mcp._tool_manager.get_tool(name).fn(**kw))

    for suffix in (".raw", ".log"):
        (tmp_path / f"saved{suffix}").write_bytes(
            (FILES / f"tran_step.binary{suffix}").read_bytes())
    file = str(tmp_path / "saved.raw")
    got = call("eng_ltspice_measure", traces=["V(out)"], file=file)
    assert got["ok"], got
    assert got["results"]["V(out)"]["by_step"][2]["parameters"] == {"rr": "2000"}
    assert got["results"]["V(out)"]["worst_case"]["highest_max"][
        "parameters"] == {"rr": "500"}
    assert call("eng_ltspice_trace", trace_name="V(out)", file=file, step=2)["ok"]
    image = call("eng_ltspice_plot", traces=["V(out)"], file=file)
    assert image["ok"] and Path(image["image"]).is_file()
    assert not call("eng_ltspice_measure", traces=["V(nope)"], file=file)["ok"]
    assert not call("eng_ltspice_measure", traces=["V(out)"], file="saved.raw")["ok"]
