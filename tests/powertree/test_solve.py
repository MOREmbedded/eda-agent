# SPDX-License-Identifier: Apache-2.0
"""The power tree solver against figures worked out by hand."""

import pytest

from eda_agent.powertree import TreeError, load_tree, solve_tree
from eda_agent.powertree.model import number

from .trees import hub, simple


def _solve(d):
    return solve_tree(load_tree(d))


def _row(result, part, mode="normal"):
    return next(r for r in result["modes"][mode]["parts"] if r["id"] == part)


def _checks(result):
    return {(f["part"], f["check"], f["level"]) for f in result["findings"]}


@pytest.mark.parametrize("text, value", [
    ("150m", 0.15), ("150 mA", 0.15), ("20uA", 20e-6), ("20\u00b5A", 20e-6), ("3.3V", 3.3),
    ("1e-3", 1e-3), (2, 2.0), ("80mOhm", 0.08), ("2600 mAh", 2.6)])
def test_numbers_take_prefixes(text, value):
    assert number(text, "x") == pytest.approx(value)


@pytest.mark.parametrize("text", ["", "abc", "1.2.3", True, None, "nan", "3V3"])
def test_what_is_not_a_number_is_refused(text):
    with pytest.raises(TreeError):
        number(text, "x")


def test_a_cascade_of_converters():
    r = _solve(simple(
        {"id": "A", "kind": "converter", "from": "VIN", "rail": "5V", "v_out": 5, "eff": 90},
        {"id": "B", "kind": "converter", "from": "5V", "rail": "1V", "v_out": 1, "eff": 80},
        {"id": "L", "kind": "load", "from": "1V", "i": 2}))
    t = r["modes"]["normal"]["totals"]
    assert t["p_in"] == pytest.approx(2 / 0.9 / 0.8)
    assert t["eff_pct"] == pytest.approx(72)
    assert _row(r, "B")["iin"] == pytest.approx(0.5)


def test_an_ldo_passes_its_load_current_and_burns_the_rest():
    r = _solve(simple(
        {"id": "U", "kind": "ldo", "from": "VIN", "rail": "3V3", "v_out": 3.3, "iq": "5m",
         "theta_ja": 20},
        {"id": "L", "kind": "load", "from": "3V3", "i": 1}))
    u = _row(r, "U")
    assert u["iin"] == pytest.approx(1.005)
    assert u["loss"] == pytest.approx(8.7 + 12 * 0.005)
    assert u["tj_max"] == pytest.approx(25 + 20 * 8.76)
    assert ("U", "temperature", "error") in _checks(r)


def test_a_resistance_drops_the_voltage_its_load_sees():
    r = _solve(simple(
        {"id": "R", "kind": "series", "from": "VIN", "rail": "V", "r": 0.5},
        {"id": "L", "kind": "load", "from": "V", "p": 22}))
    # 12 V behind 0.5 ohm into 22 W: i^2 * 0.5 - 12 i + 22 = 0, so 2 A at 11 V.
    assert _row(r, "L")["vin"] == pytest.approx(11)
    assert _row(r, "R")["loss"] == pytest.approx(2)


def test_a_rail_that_cannot_deliver_the_power_is_said_to_collapse():
    r = _solve(simple(
        {"id": "R", "kind": "series", "from": "VIN", "rail": "V", "r": 0.5},
        {"id": "L", "kind": "load", "from": "V", "p": 73}))      # 72 W is the most there is
    assert r["pass"] is False and r["complete"] is False
    assert ("V", "collapse", "error") in _checks(r)


def test_worst_case_takes_the_lowest_input_and_the_top_of_the_tolerance():
    r = _solve(simple(
        {"id": "A", "kind": "converter", "from": "VIN", "rail": "5V", "v_out": 5, "tol_pct": 2,
         "eff": 90, "eff_tol": 5, "i_max": 3},
        {"id": "L", "kind": "load", "from": "5V", "i": 1, "i_max": 2}, v_min=9, v_max=15))
    a = _row(r, "A")
    assert a["iin"] == pytest.approx(5 / 0.9 / 12)
    assert a["iin_max"] == pytest.approx(5.1 * 2 / 0.85 / 9)
    assert (a["vin_min"], a["vin_max"]) == (9, 15)
    out = a["outputs"][0]
    assert (out["v_min"], out["v_max"], out["i_max"]) == pytest.approx((4.9, 5.1, 2))


def test_ldo_worst_loss_is_at_the_highest_input_and_lowest_output():
    r = _solve(simple(
        {"id": "U", "kind": "ldo", "from": "VIN", "rail": "5V", "v_out": 5, "tol_pct": 2},
        {"id": "L", "kind": "load", "from": "5V", "i": 0.1, "i_max": 0.2}, v_min=9, v_max=15))
    assert _row(r, "U")["loss_max"] == pytest.approx((15 - 4.9) * 0.2)
    assert r["modes"]["normal"]["totals"]["p_in_max"] == pytest.approx(15 * 0.2)


def test_every_mode_balances_its_power():
    r = _solve(hub())
    for mode, body in r["modes"].items():
        lost = sum(p.get("loss", 0) for p in body["parts"])
        t = body["totals"]
        assert t["p_in"] == pytest.approx(t["p_loads"] + lost, rel=1e-6), mode


def test_modes_shutdown_and_battery_life():
    r = _solve(hub())
    assert (r["lowest_mode"], r["highest_mode"]) == ("sleep", "transmit")
    asleep = {p["id"]: p for p in r["modes"]["sleep"]["parts"]}
    assert not asleep["U1"]["on"] and asleep["U1"]["iin"] == pytest.approx(1e-6)
    assert not asleep["PA"]["on"] and asleep["PA"]["iin"] == 0
    amps = {m: b["totals"]["sources"][0]["i"] for m, b in r["modes"].items()}
    average = 0.95 * amps["sleep"] + 0.04 * amps["active"] + 0.01 * amps["transmit"]
    assert r["average"]["sources"][0]["i"] == pytest.approx(average)
    assert r["average"]["sources"][0]["life_h"] == pytest.approx(2.6 / average)


def test_a_part_can_take_another_rail_in_another_mode():
    d = {"modes": ["usb", "battery"], "parts": [
        {"id": "J1", "kind": "source", "rail": "VBUS", "v": 5},
        {"id": "BT1", "kind": "source", "rail": "VBAT", "v": 3.7},
        {"id": "U1", "kind": "converter", "from": {"usb": "VBUS", "default": "VBAT"},
         "rail": "3V3", "v_out": 3.3, "eff": 90},
        {"id": "L", "kind": "load", "from": "3V3", "i": 1}]}
    r = _solve(d)
    amps = {m: [s["i"] for s in b["totals"]["sources"]] for m, b in r["modes"].items()}
    assert amps["usb"] == pytest.approx([3.3 / 0.9 / 5, 0])
    assert amps["battery"] == pytest.approx([0, 3.3 / 0.9 / 3.7])


def test_light_load_loss_is_held_from_the_first_point_of_a_curve():
    parts = [{"id": "A", "kind": "converter", "from": "VIN", "rail": "5V", "v_out": 5,
              "eff": [["10m", 50], [1, 90]]},
             {"id": "L", "kind": "load", "from": "5V", "i": "1m"}]
    assert _row(_solve(simple(*parts)), "A")["loss"] == pytest.approx(0.05)
    parts[0]["iq"] = "1m"
    assert _row(_solve(simple(*parts)), "A")["loss"] == pytest.approx(0.005 + 0.012)


@pytest.mark.parametrize("part, load, source, check", [
    ({"kind": "ldo", "v_out": 3.3, "i_max": 0.5}, {"i": 1}, {}, "current OUT"),
    ({"kind": "ldo", "v_out": 11.9, "dropout": 0.3}, {"i": 1}, {}, "dropout"),
    ({"kind": "converter", "v_out": 5, "topology": "buck"}, {"i": 1}, {"v_min": 4}, "topology"),
    ({"kind": "converter", "v_out": 5, "topology": "boost"}, {"i": 1}, {}, "topology"),
    ({"kind": "converter", "v_out": 5, "v_in_min": 8}, {"i": 1}, {"v_min": 7}, "input low"),
    ({"kind": "converter", "v_out": 5, "v_in_max": 13}, {"i": 1}, {"v_max": 14}, "input high"),
    ({"kind": "series", "r": 0.1, "p_max": 0.05}, {"i": 1}, {}, "power"),
    ({"kind": "series", "r": 0.1, "i_max": 0.5}, {"i": 1}, {}, "current"),
])
def test_each_limit_is_checked(part, load, source, check):
    r = _solve(simple({"id": "U", "from": "VIN", "rail": "OUT", **part},
                      {"id": "L", "kind": "load", "from": "OUT", **load}, **source))
    assert ("U", check, "error") in _checks(r)
    assert r["pass"] is False


def test_the_margin_is_a_warning_and_the_limit_an_error():
    def level(amps):
        r = _solve(simple({"id": "U", "kind": "ldo", "from": "VIN", "rail": "O", "v_out": 5,
                           "i_max": 1}, {"id": "L", "kind": "load", "from": "O", "i": amps}))
        return [f["level"] for f in r["findings"]]
    assert (level(0.79), level(0.81), level(1.01)) == ([], ["warning"], ["error"])


def test_a_loads_supply_window_is_checked():
    ldo = {"id": "U", "kind": "ldo", "from": "VIN", "rail": "O", "v_out": 3.3, "tol_pct": 5}
    r = _solve(simple(ldo, {"id": "L", "kind": "load", "from": "O", "i": 1, "v_min": 3.2,
                            "v_max": 3.4}))
    assert {("L", "supply low", "error"), ("L", "supply high", "error")} <= _checks(r)


def test_an_unknown_current_is_never_a_pass():
    r = _solve(simple({"id": "L", "kind": "load", "from": "VIN"}))
    assert r["unknown_loads"] == {"L": ["normal"]}
    assert r["pass"] is None and r["complete"] is False


def test_negative_rails():
    r = _solve(simple(
        {"id": "A", "kind": "converter", "from": "VIN", "rail": "-6V", "v_out": -6, "eff": 80},
        {"id": "U", "kind": "ldo", "from": "-6V", "rail": "-5V", "v_out": -5, "tol_pct": 2},
        {"id": "L", "kind": "load", "from": "-5V", "i": -0.1, "v_min": -5.5, "v_max": -4.5}))
    assert r["pass"] is True
    assert _row(r, "A")["outputs"][0]["sign"] == -1
    assert r["modes"]["normal"]["totals"]["p_in"] == pytest.approx(0.6 / 0.8)


@pytest.mark.parametrize("change, said", [
    (lambda d: d["parts"][2].update({"from": "NOPE"}), "nothing makes the rail NOPE"),
    (lambda d: d["parts"][1].update({"from": "+1V8"}), "loops"),
    (lambda d: d["parts"][3].update(rail="+5V"), "two parts have the rail +5V"),
    (lambda d: d["parts"][5].update(amps=1), "has no amps"),
    (lambda d: d["parts"][5].update(i={"slep": 1}), "no such mode: slep"),
    (lambda d: d["parts"][5].update(i_max="1m"), "is below i"),
    (lambda d: d["parts"][3].update(eff=0.9), "efficiency is a percentage"),
    (lambda d: d["parts"][3].pop("v_out"), "v_out is missing"),
    (lambda d: d["modes"]["sleep"].update(share=0.5), "add up to"),
    (lambda d: d["parts"][8].update(i=1), "not both"),
    (lambda d: d["parts"].pop(0), "there is no source"),
])
def test_a_wrong_tree_is_refused_and_says_why(change, said):
    d = hub()
    change(d)
    with pytest.raises(TreeError, match=said.replace("+", r"\+")):
        load_tree(d)


def test_a_mode_named_off_survives_yaml(tmp_path):
    f = tmp_path / "t.yaml"
    f.write_text("modes: [on, off]\nparts:\n"
                 "  - {id: S, kind: source, v: 5}\n"
                 "  - {id: L, kind: load, from: S, i: {on: 1, off: 1u}}\n", encoding="utf-8")
    r = solve_tree(load_tree(f))
    assert r["modes"]["off"]["totals"]["p_in"] == pytest.approx(5e-6)
