# SPDX-License-Identifier: Apache-2.0
"""Trees shared by the power tree tests."""


def hub() -> dict:
    """A battery device: three modes, a buck that sleeps, two LDOs."""
    return {
        "name": "Sensor hub", "ambient_c": 40,
        "modes": {"sleep": {"share": 0.95}, "active": {"share": 0.04}, "transmit": {"share": 0.01}},
        "parts": [
            {"id": "BAT", "kind": "source", "rail": "VBAT", "v": 7.4, "v_min": 6.0, "v_max": 8.4,
             "r": "80m", "i_max": 3, "capacity_ah": 2.6},
            {"id": "F1", "kind": "series", "from": "VBAT", "rail": "VIN", "r": "30m", "i_max": 2},
            {"id": "U1", "kind": "converter", "topology": "buck", "from": "VIN", "rail": "+5V",
             "v_out": 5, "tol_pct": 2, "i_max": 2, "iq": "20u", "off_in": "sleep", "i_off": "1u",
             "eff": [["10m", 85], [0.1, 91], [1, 93]], "v_in_min": 4.5, "v_in_max": 36},
            {"id": "U2", "kind": "converter", "topology": "buck", "from": "VIN", "rail": "+3V3",
             "v_out": 3.3, "tol_pct": 1.5, "i_max": 1, "iq": "2.5u", "eff": 90},
            {"id": "U3", "kind": "ldo", "from": "+3V3", "rail": "+1V8", "v_out": 1.8,
             "tol_pct": 1, "i_max": 0.3, "iq": "1u", "dropout": 0.25, "theta_ja": 180},
            {"id": "MCU", "kind": "load", "from": "+3V3", "i": {"sleep": "4u", "default": "35m"},
             "i_max": {"sleep": "12u", "default": "80m"}, "v_min": 2.7, "v_max": 3.6},
            {"id": "Sensors", "kind": "load", "from": "+1V8",
             "i": {"sleep": "2u", "default": "12m"}, "i_max": {"sleep": "5u", "default": "20m"}},
            {"id": "PA", "kind": "load", "from": "+5V", "i": {"sleep": 0, "active": "5m",
             "transmit": "380m"}, "i_max": {"sleep": 0, "active": "8m", "transmit": "450m"}},
            {"id": "Display", "kind": "load", "from": "+5V", "p": {"sleep": 0, "default": 1.2},
             "p_max": {"sleep": 0, "default": 2}},
        ]}


def simple(*parts: dict, **source) -> dict:
    """A 12 V source on rail VIN and the given parts."""
    return {"parts": [{"id": "IN", "kind": "source", "rail": "VIN", "v": 12, **source}, *parts]}
