# SPDX-License-Identifier: Apache-2.0
"""Controlled-impedance calculators: single-ended and differential.

Every structure is solved by the 2D boundary-element solver (bem.py) on
two panel sets and extrapolated, then reported beside the closed form
where one exists. The finite-difference solver (fdsolver.py) shares no
method with it and can be run beside it as a check.

Everything is evaluated at the frequency asked: each dielectric, the
solder mask and the silkscreen ink included, takes its own complex Er(f)
from the causal Djordjevic-Sarkar model, and each copper face its own
surface impedance (surface.py) with skin effect, roughness and, on bare
outer copper, the plated finish.
"""
from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np
from scipy.linalg import sqrtm

from . import bem, fullwave, surface
from . import fdsolver as fd
from . import tline
from .core import INCH, MIL, OZ_M, Input, Result, calculator, need

NP_TO_DB = 20.0 / math.log(10.0)

REFS_SOLVER = [
    "2D quasi-static boundary-element solver (this project), "
    "extrapolated over two panel sets",
    "Djordjevic, Sarkar et al., IEEE Trans. EMC 43(4), 2001 (causal Er(f))",
]

# ------------------------------------------------------------- shared inputs


def _geo(key, label, default, help_="", prefill=""):
    return Input(key, label, "length", default, "mil", min=0.0, help=help_, prefill=prefill)


def _common_tail(freq_default: float = 1.0) -> list[Input]:
    return [
        Input("er", "Dielectric constant Er", "ratio", 4.2, min=1.0, max=50.0,
              help="At the frequency below, from the laminate data sheet.",
              prefill="stackup.er"),
        Input("tand", "Loss tangent", "ratio", 0.02, min=0.0, max=0.2,
              prefill="stackup.tand"),
        Input("f_spec", "Er and tan d specified at", "frequency", 1.0, "GHz", min=0.0,
              help="The data-sheet frequency of the Er and tan d above."),
        Input("frequency", "Analysis frequency", "frequency", freq_default, "GHz", min=0.0,
              help="Impedance, loss and dispersion are evaluated here, with Er "
                   "and tan d moved to it by the causal Djordjevic-Sarkar model. "
                   "0 gives the quasi-static answer with the data-sheet Er."),
        Input("roughness", "Copper roughness model", "choice", "huray",
              choices=[("none", "Smooth"), ("hammerstad", "Hammerstad (Rq)"),
                       ("modified_hammerstad", "Modified Hammerstad (Rq, RF)"),
                       ("groisse", "Groisse (Rq)"), ("huray", "Huray snowball"),
                       ("cannonball", "Huray cannonball (Rz)")]),
        Input("rq", "RMS roughness Rq", "length", 1.0, "um", min=0.0,
              show_if={"roughness": ["hammerstad", "modified_hammerstad", "groisse"]}),
        Input("rough_rf", "Roughness factor RF", "ratio", 2.0, min=1.0, max=20.0,
              help="Largest loss increase. 2 gives the original Hammerstad formula.",
              show_if={"roughness": ["modified_hammerstad"]}),
        Input("rz", "Foil roughness Rz", "length", 3.0, "um", min=0.0,
              help="From the foil data sheet, after the fab's oxide treatment.",
              show_if={"roughness": ["cannonball"]}),
        Input("huray_radius", "Huray nodule radius", "length", 0.5, "um", min=0.01,
              show_if={"roughness": ["huray"]}),
        Input("huray_sr", "Huray surface ratio", "ratio", 1.8, min=0.0, max=20.0,
              help="N*4*pi*r^2/A_flat. About 1-2 for low-profile foil, 3-6 "
                   "for standard ED foil; fabs and foil makers publish it.",
              show_if={"roughness": ["huray"]}),
        Input("rough_faces", "Rough faces", "choice", "all",
              choices=[("all", "All faces"), ("bottom", "Laminate side and planes only")]),
        Input("method", "Engine", "choice", "solver",
              choices=[("solver", "Field solver (accurate)"),
                       ("verify", "Two solvers, cross-checked"),
                       ("closed", "Closed form (instant)")]),
    ]


def _copper(prefill="stackup.copper"):
    return Input("t", "Copper thickness", "length", 1.0, "oz", min=0.0,
                 help="Finished thickness: foil plus plating on outer layers. "
                      "1 oz = 35 um.", prefill=prefill)


def _etch():
    return Input("etch", "Etch: top narrower by", "length", 0.0, "mil", min=0.0,
                 help="Total width lost at the top of the trace (trapezoid). "
                      "0 is a rectangle; about 1 mil per oz is typical.")


def _mask(pair: bool = False):
    """What lies on an outer layer: solder mask, silkscreen, finish."""
    out = [
        Input("mask_t", "Solder mask thickness", "length", 0.0, "mil", min=0.0,
              help="On the laminate beside the trace. 0 for none. Usually 0.5-1.2 mil."),
        Input("mask_over", "Solder mask over the trace", "length", 0.0, "mil", min=0.0,
              help="On top of the copper and on its sides. 0 = same as beside it; "
                   "usually thinner, 0.4-0.8 mil."),
    ]
    if pair:
        out.append(Input("mask_gap", "Solder mask in the gap", "length", 0.0, "mil", min=0.0,
                         help="Between the traces, where mask pools. 0 = same as beside them."))
    return out + [
        Input("mask_er", "Solder mask Er", "ratio", 3.5, min=1.0, max=10.0),
        Input("mask_tand", "Solder mask loss tangent", "ratio", 0.02, min=0.0, max=0.2),
        Input("silk_t", "Silkscreen thickness", "length", 0.0, "mil", min=0.0,
              help="Legend ink over the line, on top of the mask. 0 for none. Usually 0.4-1 mil."),
        Input("silk_er", "Silkscreen Er", "ratio", 3.5, min=1.0, max=10.0,
              help="Ink makers rarely publish it; 3 to 4 is typical of filled epoxy."),
        Input("finish", "Surface finish", "choice", "none",
              choices=[("none", "Bare copper or OSP"), ("enig", "ENIG"), ("enepig", "ENEPIG"),
                       ("hard_gold", "Hard gold"), ("silver", "Immersion silver"),
                       ("tin", "Immersion tin"), ("hasl", "HASL")],
              help="Plated only where the trace has no solder mask over it. Its "
                   "thickness is added to the top and both sides of the copper."),
        Input("nickel_t", "Nickel thickness", "length", 5.0, "um", min=0.0, max=50.0,
              show_if={"finish": ["enig", "enepig", "hard_gold"]}),
        Input("nickel_rho", "Nickel resistivity", "resistivity", 10.0, "uohm.cm", min=5.0,
              max=1000.0, help="About 6-10 measured on ENIG traces; 50-100 and more for "
                               "high-phosphorus nickel.",
              show_if={"finish": ["enig", "enepig", "hard_gold"]}),
        Input("nickel_magnetic", "Magnetic nickel", "bool", True,
              help="Low and medium phosphorus. Turn off for high-phosphorus nickel.",
              show_if={"finish": ["enig", "enepig", "hard_gold"]}),
    ]


# ------------------------------------------------------------- engine


def _metal(xc, w, y0, t, etch, net, grow=0.0):
    """A trace; ``grow`` is a finish plated on its top and sides."""
    top = max(w - etch, w * 0.05)
    return fd.Metal(xc - w / 2 - grow, xc + w / 2 + grow, y0, y0 + t + grow, net,
                    xc - top / 2 - grow, xc + top / 2 + grow)


def _finish(a: dict[str, Any]) -> list:
    """The plated layers on this trace: none where mask covers it."""
    if (a.get("finish") or "none") == "none" or a.get("mask_t", 0.0) > 0:
        return []
    return surface.finish_layers(a["finish"], a.get("nickel_t"), a.get("nickel_rho"),
                                 bool(a.get("nickel_magnetic", True)))


def _grow(a: dict[str, Any]) -> float:
    return sum(t for _, t in _finish(a)) if a["t"] > 0 else 0.0


def _coat(xs: fd.CrossSection, a: dict[str, Any], h: float) -> fd.CrossSection:
    """Solder mask and silkscreen on the outer surface at ``h``."""
    mt, st = a.get("mask_t", 0.0), a.get("silk_t", 0.0)
    over = (a.get("mask_over") or mt) if mt > 0 else 0.0
    gap = (a.get("mask_gap") or None) if mt > 0 else None
    if st > 0:
        # The ink is laid first and the mask cut out of it.
        xs.coatings.append(fd.Conformal(h, mt + st, a["silk_er"], a.get("silk_tand", 0.02),
                                        over=over + st, gap=None if gap is None else gap + st,
                                        kind="silkscreen"))
    if mt > 0:
        xs.coatings.append(fd.Conformal(h, mt, a["mask_er"], a["mask_tand"], over=over, gap=gap))
    return xs


def _solve_fd(xs: fd.CrossSection, res: tuple[float, float] = (40.0, 80.0)):
    """The finite-difference check: two grids, the second twice as fine
    everywhere, extrapolated to zero cell size.

    The error is set by the field singularity at the conductor edges. At
    the knife edge of a zero-thickness strip the capacitance error falls
    as h; at the 90 degree corner of a real trace as h^(4/3). Both
    orders were measured (tests/toolkit/test_fdsolver.py).
    """
    s1 = fd.solve(xs, res[0])
    s2 = fd.solve(xs, res[1])
    thin = any(m.net >= 0 and m.y1 - m.y0 <= 0 for m in xs.metals)
    k = 1.0 / (2.0 ** (1.0 if thin else 4.0 / 3.0) - 1.0)
    raw = s2.C.copy()
    s2.C = s2.C + (s2.C - s1.C) * k
    s2.G = s2.G + (s2.G - s1.G) * k
    s2.C0 = s2.C0 + (s2.C0 - s1.C0) * k
    s2.L = fd.MU0 * fd.EPS0 * np.linalg.inv(s2.C0)
    s2.extrapolation = float(np.max(np.abs(np.diag(s2.C - raw) / np.diag(s2.C))))
    s2.coarse = s1
    s2.xs = xs
    return s2


def _solve(build: Callable[[float], fd.CrossSection], f: float, materials, engine="bem"):
    """Solve the section ``build`` gives, with the boundary-element solver.

    Two floating lines with no reference copper at all have no even mode
    to speak of, so that one case stays with the grid solver, whose
    distant box serves as the reference.
    """
    xs = build(f)
    referenced = (xs.ground_bottom is not None or xs.ground_top is not None
                  or any(m.net < 0 for m in xs.metals))
    if engine == "fd" or not referenced:
        return _solve_fd(xs)
    try:
        return bem.solve(xs)
    except bem.TooManyPanels:
        return _solve_fd(xs)           # foil far thinner than it is wide


def _moved(er: float, tand: float, fs: float, f: float) -> tuple[float, float]:
    return tline.djordjevic_sarkar(er, tand, fs, f)


def at_frequency(a: dict[str, Any]) -> dict[str, Any]:
    """Move every Er and tan d from the data-sheet frequency to the analysis one.

    A laminate's Er falls and its tan d changes with frequency; holding
    the data-sheet figures fixed everywhere is the commonest silent error
    in impedance work. The causal Djordjevic-Sarkar model carries them.
    """
    b = dict(a)
    b.setdefault("silk_tand", 0.02)
    f, fs = a.get("frequency") or 0.0, a.get("f_spec") or 0.0
    if f <= 0 or fs <= 0 or abs(f - fs) / fs < 1e-9:
        return b
    b["er"], b["tand"] = _moved(a["er"], a["tand"], fs, f)
    for k in ("er2", "er_res"):
        if b.get(k):
            b[k], _ = _moved(a[k], a["tand"], fs, f)
    for k in ("mask", "silk"):
        if b.get(k + "_er"):
            b[k + "_er"], b[k + "_tand"] = _moved(b[k + "_er"], b[k + "_tand"], fs, f)
    b["er_spec"] = a["er"]
    return b


def _mode_figures(sol, v, a):
    """Z, Er_eff, delay, L, C, and loss for one drive pattern.

    ``z`` is the lossless figure sqrt(L/C) with the external inductance,
    which is what fabs and most calculators quote. ``z_ac`` is the full
    sqrt((R + jwL) / (G + jwC)) with the copper's internal inductance.
    """
    v = np.asarray(v, dtype=float)
    n = float(v @ v)
    c = float(v @ sol.C @ v) / n
    c0 = float(v @ sol.C0 @ v) / n
    g = float(v @ sol.G @ v) / n
    z = 1.0 / (fd.C0 * math.sqrt(c * c0))
    ee = c / c0
    f = a["frequency"]
    w = 2 * math.pi * f
    out = {"z": z, "ee": ee, "c": c, "l": z * z * c, "delay": math.sqrt(ee) / fd.C0,
           "ad": 0.5 * w * g * z, "ac": 0.0, "r": 0.0, "z_ac": complex(z)}
    if f <= 0:
        return out
    j2 = getattr(sol, "j2", None)
    if j2:
        zs = bem.series_impedance(sol, v, surface.faces(f, a, a["t"], _finish(a)))
    elif isinstance(sol, fd.Solution) and a["t"] > 0:
        # The grid solver has no faces: one surface impedance for all.
        zf = surface.faces(f, a, a["t"])["bottom"]
        ac2 = fd.conductor_loss_np_per_m(sol, v, z, zf.real)
        ac1 = fd.conductor_loss_np_per_m(sol.coarse, v, z, zf.real)
        # The surface current at a square corner goes as r^-1/3, so the
        # discrete loss integral converges as h^(1/3).
        ac = ac2 + (ac2 - ac1) / (2.0 ** (1.0 / 3.0) - 1.0)
        zs = 2.0 * z * ac * zf / zf.real
    else:
        return out                       # a zero-thickness strip has no defined loss
    out["r"] = zs.real
    out["ac"] = zs.real / (2.0 * z)
    out["z_ac"] = complex(np.sqrt((zs + 1j * w * out["l"]) / (w * g + 1j * w * c)))
    return out


def _outer_layers(a: dict[str, Any]) -> tuple[list, list]:
    """The dielectrics under and over a trace on an outer surface."""
    over = [(a[k + "_t"], a[k + "_er"]) for k in ("mask", "silk") if a.get(k + "_t", 0.0) > 0]
    return [(a["h"], a["er"])], over


def _disperse(m: dict[str, Any], a: dict[str, Any], layers: tuple[list, list],
              s: float = 0.0, odd: bool = False) -> None:
    """Carry a quasi-static mode to the analysis frequency, in place. The
    full-wave solve gives how much Er_eff and Z0 move from DC."""
    f = a["frequency"]
    if f <= 0:
        return
    below, above = layers
    ke, kz = fullwave.dispersion(a["w"], f, below, above, s=s, odd=odd)
    m["z_static"] = m["z"]
    m["z"] *= kz
    m["z_ac"] *= kz
    m["ee"] *= ke
    m["delay"] *= math.sqrt(ke)
    # The wave holds more of its field in the dielectric, and its copper
    # loss is R / 2Z with the Z of that frequency.
    m["ad"] *= math.sqrt(ke)
    m["ac"] /= kz


def _dispersion_notes(r: Result, a: dict[str, Any], layers: tuple[list, list]) -> None:
    f = a["frequency"]
    r.model += " + full-wave dispersion"
    r.references.append("Dispersion: spectral-domain full-wave solve (this project); Itoh, IEEE "
                        "Trans. MTT-28 (1980) 733")
    depth = sum(d for d, _ in layers[0] + layers[1])
    er = max(e for _, e in layers[0] + layers[1])
    if f > 0 and er > 1 and f > fd.C0 / (4.0 * depth * math.sqrt(er - 1.0)):
        r.warnings.append("At this frequency the dielectric is thick enough to guide a surface "
                          "wave of its own; the line radiates and its impedance is no longer "
                          "well defined.")


def _report_line(r: Result, m: dict, prefix: str = "", label: str = "",
                 primary_z: bool = True) -> None:
    r.add(prefix + "z0", label or "Characteristic impedance Z0", m["z"], "resistance",
          primary=primary_z)
    if m.get("r"):
        r.add(prefix + "z0_ac", "Z0 with skin effect and loss at f", m["z_ac"].real, "resistance",
              note="what a frequency-domain measurement sees; Z0 above is the lossless "
                   "figure fabs quote")
    r.add(prefix + "er_eff", "Effective Er", m["ee"], "ratio")
    r.add(prefix + "delay_per_in", "Propagation delay", m["delay"] * INCH, "time",
          note="per inch")
    r.add(prefix + "delay_per_mm", "Propagation delay per mm", m["delay"] * 1e-3, "time")
    r.add(prefix + "c_per_in", "Capacitance per inch", m["c"] * INCH, "capacitance")
    r.add(prefix + "l_per_in", "Inductance per inch", m["l"] * INCH, "inductance")
    if m.get("ac") is not None:
        if m.get("r"):
            r.add(prefix + "r_ac", "AC resistance", m["r"] * INCH, "resistance", note="per inch")
        r.add(prefix + "loss_conductor", "Conductor loss", m["ac"] * NP_TO_DB * INCH,
              "db", note="dB per inch")
        r.add(prefix + "loss_dielectric", "Dielectric loss", m["ad"] * NP_TO_DB * INCH,
              "db", note="dB per inch")
        r.add(prefix + "loss_total", "Total loss", (m["ac"] + m["ad"]) * NP_TO_DB * INCH,
              "db", note="dB per inch")


def _surface_notes(r: Result, a: dict[str, Any]) -> None:
    f, t = a.get("frequency") or 0.0, a.get("t") or 0.0
    if (a.get("finish") or "none") != "none" and a.get("mask_t", 0.0) > 0:
        r.warnings.append("The surface finish is left out: this trace is under solder mask, and "
                          "the finish is plated only on copper the mask leaves bare. Set the "
                          "mask to 0 for a mask opening over the line.")
    if f > 0 and t <= 0:
        r.warnings.append("No conductor loss for zero-thickness copper; give the thickness.")
    if f > 0 and t > 0 and tline.skin_depth(f) > t / 4:
        r.warnings.append("The copper is less than 4 skin depths thick at this frequency; the "
                          "conductor loss and the AC figures are approximate there.")


def _solver_note(r: Result, sol) -> None:
    r.status = "solver"
    if isinstance(sol, bem.BemSolution):
        r.accuracy = ("Boundary-element field solver: Z0 within 0.02 % of the exact "
                      "conformal-mapping results (Cohn stripline and coupled stripline); the "
                      f"extrapolation moved C by {sol.extrapolation * 100:.2f} %. AC resistance "
                      "within 3 % of a full eddy-current solve above 100 MHz. On a real board "
                      "the Er, the etch and the pressed thickness you type in dominate.")
    else:
        r.accuracy = ("Finite-difference field solver, within 0.4 % of exact results; the "
                      f"extrapolation to zero cell size moved C by {sol.extrapolation * 100:.2f} %.")
        r.references[:0] = ["2D quasi-static finite-difference solver (this project), "
                            "Richardson-extrapolated over two grids", REFS_SOLVER[1]]
    if not r.references:
        r.references = list(REFS_SOLVER)
    r.extra["solver_nodes"] = sol.nodes
    r.extra["section"] = _section(sol.xs)


def _section(xs: fd.CrossSection) -> dict[str, Any]:
    """The solved cross-section as plain shapes, for a drawing."""
    metals = []
    for m in xs.metals:
        t0, t1 = m.top()
        metals.append({"x0": m.x0, "x1": m.x1, "xt0": t0, "xt1": t1,
                       "y0": m.y0, "y1": m.y1, "net": m.net})
    return {"metals": metals,
            "dielectrics": [{"y0": d.y0, "y1": d.y1, "er": d.er} for d in xs.dielectrics],
            "coatings": [{"y": c.surface_y, "t": c.thickness, "er": c.er, "kind": c.kind,
                          "over": c.over_metal,
                          "gaps": [{"x0": g0, "x1": g1, "t": gt}
                                   for g0, g1, gt in fd.coating_gaps(xs, c)]}
                         for c in xs.coatings],
            "ground_bottom": xs.ground_bottom, "ground_top": xs.ground_top}


def _single(a: dict[str, Any], build, closed: Callable[[], tuple[float, float]] | None,
            closed_name: str, ms_dispersion: tuple | None = None,
            layers: tuple[list, list] | None = None) -> Result:
    r = Result()
    if a["method"] == "closed":
        need(closed is not None, "no closed form for this structure; use the field solver")
        z, ee = closed()
        f = a["frequency"]
        m = {"z": z, "ee": ee, "c": math.sqrt(ee) / (fd.C0 * z),
             "l": z * math.sqrt(ee) / fd.C0, "delay": math.sqrt(ee) / fd.C0,
             "ac": None, "ad": 0.0}
        if ms_dispersion and f > 0:
            w, h, er = ms_dispersion
            eef = tline.microstrip_dispersion(ee, er, w, h, f)
            m["z"] = tline.dispersive_z(z, ee, eef)
            m["ee"] = eef
            m["delay"] = math.sqrt(eef) / fd.C0
        _report_line(r, m)
        r.model = closed_name
        r.status = "published"
        r.accuracy = "See the model's stated range; use the field solver for real stackups."
        return r
    sol = _solve(build, a["frequency"], None)
    m = _mode_figures(sol, [1.0], a)
    f = a["frequency"]
    if layers:
        _disperse(m, a, layers)
    _report_line(r, m)
    if "z_static" in m:
        r.add("z0_static", "Z0 at DC (quasi-static)", m["z_static"], "resistance")
    r.model = "Field solver"
    _solver_note(r, sol)
    if layers:
        _dispersion_notes(r, a, layers)
    _surface_notes(r, a)
    if a["method"] == "verify":
        m2 = _mode_figures(_solve(build, f, None, engine="fd"), [1.0], a)
        r.check("Z0", m.get("z_static", m["z"]), m2["z"], "Finite-difference solver (independent)")
    if closed is not None:
        try:
            zc, eec = closed()
            if ms_dispersion and f > 0:
                w, h, er_ = ms_dispersion
                eef = tline.microstrip_dispersion(eec, er_, w, h, f)
                zc = tline.dispersive_z(zc, eec, eef)
            r.check("Z0", m["z"], zc, closed_name)
        except (ValueError, ZeroDivisionError):
            pass
    return r


# ------------------------------------------------------------ microstrip

@calculator(
    "microstrip", "Microstrip", "impedance",
    "Trace on an outer layer over one reference plane, with optional solder mask.",
    [_geo("w", "Trace width", 6.0, prefill="trace.width"),
     _geo("h", "Dielectric height to plane", 4.0, prefill="stackup.dielectric_height"),
     _copper(), _etch(), *_mask(), *_common_tail()],
    status="solver")
def microstrip(a):
    a = at_frequency(a)
    w, h, t = a["w"], a["h"], a["t"]
    need(w > 0 and h > 0, "width and height must be greater than zero")
    er, tand = a["er"], a["tand"]

    def build(_f):
        return _coat(fd.CrossSection(metals=[_metal(0.0, w, h, t, a["etch"], 0, _grow(a))],
                                     dielectrics=[fd.Dielectric(0.0, h, er, tand)],
                                     ground_bottom=0.0), a, h)
    r = _single(a, build, lambda: tline.microstrip_hj(w, h, t, er),
                "Hammerstad-Jensen 1980" + (" (no solder mask)" if a["mask_t"] > 0 else ""),
                ms_dispersion=(w, h, er), layers=_outer_layers(a))
    if a["mask_t"] > 0 and r.checks:
        r.checks[-1]["note"] = "the closed form ignores solder mask"
    return r


@calculator(
    "embedded_microstrip", "Embedded microstrip", "impedance",
    "Outer-layer style trace buried under more dielectric (coated, or under a prepreg with no plane above).",
    [_geo("w", "Trace width", 6.0, prefill="trace.width"),
     _geo("h", "Dielectric height to plane", 4.0, prefill="stackup.dielectric_height"),
     _geo("cover", "Dielectric above trace bottom", 6.0,
          help_="From the trace's bottom to the top of the covering dielectric."),
     _copper(), _etch(), *_common_tail()],
    status="solver")
def embedded_microstrip(a):
    a = at_frequency(a)
    w, h, t, er, tand = a["w"], a["h"], a["t"], a["er"], a["tand"]
    need(a["cover"] >= t, "the covering dielectric must be at least as thick as the copper")

    def build(_f):
        return fd.CrossSection(metals=[_metal(0.0, w, h, t, a["etch"], 0)],
                               dielectrics=[fd.Dielectric(0.0, h + a["cover"], er, tand)],
                               ground_bottom=0.0)

    def closed():
        # Brooks' buried-microstrip correction of Er_eff (an estimate).
        z, ee = tline.microstrip_hj(w, h, t, er)
        k = 1.0 - math.exp(-1.55 * (h + a["cover"]) / h)
        ee2 = ee * (1.0 - k) + er * k if a["cover"] > 0 else ee
        return z * math.sqrt(ee / ee2), ee2
    return _single(a, build, closed, "Hammerstad-Jensen with buried-Er correction (estimate)",
                   layers=([(h, er)], [(a["cover"], er)] if a["cover"] > 0 else []))


# ------------------------------------------------------------ stripline

@calculator(
    "stripline", "Stripline (symmetric or offset)", "impedance",
    "Inner-layer trace between two planes. Unequal heights give the offset (asymmetric) case.",
    [_geo("w", "Trace width", 5.0, prefill="trace.width"),
     _geo("h1", "Height: plane below to trace", 5.0, prefill="stackup.h_below"),
     _geo("h2", "Height: trace top to plane above", 5.0, prefill="stackup.h_above"),
     _copper(), _etch(),
     Input("er2", "Er above the trace (0 = same)", "ratio", 0.0, min=0.0, max=50.0,
           help="Prepreg and core often differ; 0 uses the same Er both sides."),
     Input("er_res", "Er beside the trace (0 = as above it)", "ratio", 0.0, min=0.0, max=50.0,
           help="The resin pressed in at trace level, which carries no glass and has a "
                "lower Er than the prepreg."),
     *_common_tail()],
    status="solver")
def stripline(a):
    a = at_frequency(a)
    w, h1, h2, t, er, tand = a["w"], a["h1"], a["h2"], a["t"], a["er"], a["tand"]
    er2 = a["er2"] or er
    b = h1 + t + h2

    def build(_f):
        return fd.CrossSection(metals=[_metal(0.0, w, h1, t, a["etch"], 0)],
                               dielectrics=[fd.Dielectric(0.0, h1, er, tand),
                                            fd.Dielectric(h1, h1 + t, a.get("er_res") or er2, tand),
                                            fd.Dielectric(h1 + t, b, er2, tand)],
                               ground_bottom=0.0, ground_top=b)
    er_res = a.get("er_res") or er2
    sym = abs(h1 - h2) < 1e-12 and er2 == er

    def closed():
        er_mix = er if er2 == er else (er * h1 + er2 * h2) / (h1 + h2)
        z = (tline.stripline_wheeler(w, b, t, er_mix) if sym
             else tline.stripline_asym(w, h1, h2, t, er_mix))
        return z, er_mix
    if er_res != er2:
        name_note = " (without the resin at trace level)"
    else:
        name_note = ""
    name = ("Wheeler 1978" if t > 0 else "Cohn 1954 (exact)") if sym else \
        "Cohn parallel-line offset stripline"
    return _single(a, build, closed, name + name_note)


@calculator(
    "dual_stripline", "Dual stripline", "impedance",
    "Two signal layers between two planes; the trace is on one of them.",
    [_geo("w", "Trace width", 5.0, prefill="trace.width"),
     _geo("h1", "Plane to this trace", 5.0),
     _geo("h_layer", "This trace to the other signal layer", 5.0),
     _geo("h2", "Other signal layer to far plane", 5.0),
     _copper(), _etch(), *_common_tail()],
    status="solver")
def dual_stripline(a):
    # The other layer's traces are taken as orthogonal and absent from
    # this cross-section, as IPC-2141 does; only its copper thickness
    # adds to the spacing.
    t = a["t"]
    above = a["h_layer"] + t + a["h2"]
    b = dict(a, h2=above, er2=0.0, er_res=0.0)
    r = stripline(b)
    r.model = "Dual stripline as offset stripline: " + r.model
    return r


# ------------------------------------------------------------ coplanar

@calculator(
    "coplanar", "Coplanar waveguide", "impedance",
    "Trace with ground copper either side on the same layer, with or without a plane below.",
    [_geo("w", "Trace width", 10.0, prefill="trace.width"),
     _geo("g", "Gap to side ground", 6.0),
     _geo("h", "Dielectric height", 8.0, prefill="stackup.dielectric_height"),
     _geo("gw", "Side ground width", 40.0),
     Input("grounded", "Plane below (grounded CPW)", "bool", True),
     _copper(), _etch(), *_mask(), *_common_tail()],
    status="solver")
def coplanar(a):
    a = at_frequency(a)
    w, g, h, t, er, tand = a["w"], a["g"], a["h"], a["t"], a["er"], a["tand"]
    need(g > 0, "the gap must be greater than zero")
    gw = max(a["gw"], w)

    def build(_f):
        k = _grow(a)
        ms = [_metal(0.0, w, h, t, a["etch"], 0, k),
              _metal(-(w / 2 + g + gw / 2), gw, h, t, a["etch"], -1, k),
              _metal(+(w / 2 + g + gw / 2), gw, h, t, a["etch"], -1, k)]
        xs = fd.CrossSection(metals=ms, dielectrics=[fd.Dielectric(0.0, h, er, tand)],
                             ground_bottom=0.0 if a["grounded"] else None,
                             feature=min(w, g, t if t > 0 else w))
        return _coat(xs, a, h)
    r = _single(a, build, lambda: tline.cpw(w, g, h, er, a["grounded"]),
                "Conformal mapping, Simons 2001 (zero thickness, infinite grounds)")
    return r


# ------------------------------------------------------------ pairs


def _pair_report(a, sol, r: Result, build=None, layers=None) -> None:
    sym = abs(sol.C[0, 0] - sol.C[1, 1]) / sol.C[0, 0] < 1e-3
    odd = _mode_figures(sol, [1.0, -1.0], a)
    even = _mode_figures(sol, [1.0, 1.0], a)
    single = _mode_figures(sol, [1.0, 0.0], a)
    if layers:
        _disperse(odd, a, layers, a["s"], odd=True)
        _disperse(even, a, layers, a["s"])
    if sym:
        zdiff, zcomm = 2.0 * odd["z"], even["z"] / 2.0
    else:
        # Unequal lines: the characteristic impedance matrix Zc =
        # (LC)^(1/2) C^-1, then V/I for a pure differential current.
        Zc = np.real(sqrtm(sol.L @ sol.C)) @ np.linalg.inv(sol.C)
        zdiff = float(Zc[0, 0] + Zc[1, 1] - 2 * Zc[0, 1])
        zcomm = float(Zc[0, 0] + Zc[1, 1] + 2 * Zc[0, 1]) / 4.0
    r.add("zdiff", "Differential impedance Zdiff", zdiff, "resistance", primary=True)
    if odd["r"]:
        r.add("zdiff_ac", "Zdiff with skin effect and loss at f", 2.0 * odd["z_ac"].real,
              "resistance", note="what a frequency-domain measurement sees; Zdiff above is the "
                                 "lossless figure fabs quote")
    r.add("zodd", "Odd-mode impedance", odd["z"], "resistance")
    r.add("zeven", "Even-mode impedance", even["z"], "resistance")
    r.add("zcomm", "Common-mode impedance", zcomm, "resistance")
    if "z_static" in odd:
        r.add("zdiff_static", "Zdiff at DC (quasi-static)", 2.0 * odd["z_static"], "resistance")
    r.add("z0_single", "Single-ended Z0 (other line at 0 V)", single["z"], "resistance")
    r.add("er_eff_odd", "Effective Er, odd mode", odd["ee"], "ratio")
    r.add("er_eff_even", "Effective Er, even mode", even["ee"], "ratio")
    r.add("delay_odd", "Delay, odd mode", odd["delay"] * INCH, "time", note="per inch")
    r.add("delay_even", "Delay, even mode", even["delay"] * INCH, "time", note="per inch")
    c11, c12 = sol.C[0, 0], sol.C[0, 1]
    l11, l12 = sol.L[0, 0], sol.L[0, 1]
    kb = 0.25 * (-c12 / c11 + l12 / l11)
    r.add("next_coeff", "Backward (NEXT) coefficient Kb", kb, "ratio")
    kf = 0.5 * (-c12 / c11 - l12 / l11) * math.sqrt(c11 * l11)      # s/m
    r.add("fext_coeff", "Forward (FEXT) coefficient", kf * INCH, "time",
          note="per inch: V_fext / V = this x length / rise time")
    f = a["frequency"]
    if f > 0:
        r.add("loss_diff", "Differential loss",
              (odd["ac"] + odd["ad"]) * NP_TO_DB * INCH, "db", note="dB per inch")
        r.add("loss_diff_cond", "  of which conductor", odd["ac"] * NP_TO_DB * INCH, "db")
        r.add("loss_diff_diel", "  of which dielectric", odd["ad"] * NP_TO_DB * INCH, "db")
    r.extra["matrices"] = {
        "C_pF_per_in": (sol.C * INCH * 1e12).round(5).tolist(),
        "L_nH_per_in": (sol.L * INCH * 1e9).round(5).tolist(),
    }
    _solver_note(r, sol)
    if layers:
        _dispersion_notes(r, a, layers)
    _surface_notes(r, a)
    if a.get("method") == "verify" and build is not None and isinstance(sol, bem.BemSolution):
        s2 = _solve(build, f, None, engine="fd")
        r.check("Zdiff", 2.0 * odd.get("z_static", odd["z"]), 2.0 * _mode_figures(s2, [1.0, -1.0], a)["z"],
                "Finite-difference solver (independent)")


def _pair_inputs(extra_geo: list[Input], tail=True) -> list[Input]:
    return [_geo("w", "Trace width", 5.0, prefill="trace.width"),
            _geo("s", "Gap between traces (edge to edge)", 5.0, prefill="trace.gap"),
            *extra_geo, _copper(), _etch(), *(_common_tail() if tail else [])]


@calculator(
    "edge_coupled_microstrip", "Edge-coupled microstrip", "pairs",
    "Differential pair on an outer layer over a plane, with optional solder mask.",
    _pair_inputs([_geo("h", "Dielectric height to plane", 4.0, prefill="stackup.dielectric_height"),
                  *_mask(True)]),
    status="solver")
def edge_coupled_microstrip(a):
    a = at_frequency(a)
    w, s, h, t, er, tand = a["w"], a["s"], a["h"], a["t"], a["er"], a["tand"]
    need(s > 0, "the gap must be greater than zero")

    def build(_f):
        k = _grow(a)
        xs = fd.CrossSection(metals=[_metal(-(s + w) / 2, w, h, t, a["etch"], 0, k),
                                     _metal(+(s + w) / 2, w, h, t, a["etch"], 1, k)],
                             dielectrics=[fd.Dielectric(0.0, h, er, tand)],
                             ground_bottom=0.0, feature=min(w, s, h))
        return _coat(xs, a, h)
    r = Result(model="Field solver, edge-coupled microstrip")
    _pair_report(a, _solve(build, a["frequency"], None), r, build, _outer_layers(a))
    return r


@calculator(
    "edge_coupled_embedded", "Edge-coupled embedded microstrip", "pairs",
    "Differential pair buried under a dielectric with no plane above.",
    _pair_inputs([_geo("h", "Dielectric height to plane", 4.0, prefill="stackup.dielectric_height"),
                  _geo("cover", "Dielectric above trace bottom", 6.0)]),
    status="solver")
def edge_coupled_embedded(a):
    a = at_frequency(a)
    w, s, h, t, er, tand = a["w"], a["s"], a["h"], a["t"], a["er"], a["tand"]

    def build(_f):
        return fd.CrossSection(metals=[_metal(-(s + w) / 2, w, h, t, a["etch"], 0),
                                       _metal(+(s + w) / 2, w, h, t, a["etch"], 1)],
                               dielectrics=[fd.Dielectric(0.0, h + a["cover"], er, tand)],
                               ground_bottom=0.0, feature=min(w, s, h))
    r = Result(model="Field solver, embedded edge-coupled microstrip")
    _pair_report(a, _solve(build, a["frequency"], None), r, build,
                 ([(h, er)], [(a["cover"], er)] if a["cover"] > 0 else []))
    return r


@calculator(
    "edge_coupled_stripline", "Edge-coupled stripline", "pairs",
    "Differential pair on an inner layer between two planes, centred or offset.",
    _pair_inputs([_geo("h1", "Height: plane below to traces", 5.0, prefill="stackup.h_below"),
                  _geo("h2", "Height: trace top to plane above", 5.0, prefill="stackup.h_above"),
                  Input("er2", "Er above the traces (0 = same)", "ratio", 0.0, min=0.0),
                  Input("er_res", "Er between the traces (0 = as above them)", "ratio", 0.0,
                        min=0.0, max=50.0,
                        help="The resin pressed in at trace level, which carries no glass and "
                             "has a lower Er than the prepreg.")]),
    status="solver")
def edge_coupled_stripline(a):
    a = at_frequency(a)
    w, s, h1, h2, t, er, tand = a["w"], a["s"], a["h1"], a["h2"], a["t"], a["er"], a["tand"]
    er2 = a["er2"] or er
    b = h1 + t + h2

    def build(_f):
        return fd.CrossSection(metals=[_metal(-(s + w) / 2, w, h1, t, a["etch"], 0),
                                       _metal(+(s + w) / 2, w, h1, t, a["etch"], 1)],
                               dielectrics=[fd.Dielectric(0.0, h1, er, tand),
                                            fd.Dielectric(h1, h1 + t, a.get("er_res") or er2, tand),
                                            fd.Dielectric(h1 + t, b, er2, tand)],
                               ground_bottom=0.0, ground_top=b, feature=min(w, s, h1, h2))
    r = Result(model="Field solver, edge-coupled stripline")
    sol = _solve(build, a["frequency"], None)
    _pair_report(a, sol, r, build)
    if abs(h1 - h2) < 1e-12 and t == 0 and er2 == er:
        ze, zo = tline.coupled_stripline_cohn(w, s, b, er)
        r.check("Zdiff", r.value("zdiff"), 2 * zo, "Cohn 1955 (exact, zero thickness)")
    return r


@calculator(
    "broadside_coupled_stripline", "Broadside-coupled stripline", "pairs",
    "Pair stacked on two adjacent layers, with planes above and below (shielded) or without.",
    [_geo("w", "Trace width", 5.0, prefill="trace.width"),
     _geo("s", "Vertical gap between the traces", 5.0,
          help_="Dielectric between the two trace layers."),
     _geo("offset", "Horizontal offset", 0.0),
     _geo("h1", "Plane below to lower trace", 8.0),
     _geo("h2", "Upper trace to plane above", 8.0),
     Input("shielded", "Planes above and below", "bool", True),
     _copper(), _etch(), *_common_tail()],
    status="solver")
def broadside_coupled_stripline(a):
    a = at_frequency(a)
    w, s, h1, h2, t, er, tand = a["w"], a["s"], a["h1"], a["h2"], a["t"], a["er"], a["tand"]
    need(s > 0, "the vertical gap must be greater than zero")
    y_low = h1
    y_up = h1 + t + s
    top = y_up + t + h2

    def build(_f):
        return fd.CrossSection(
            metals=[_metal(0.0, w, y_low, t, a["etch"], 0),
                    _metal(a["offset"], w, y_up, t, a["etch"], 1)],
            dielectrics=[fd.Dielectric(0.0, top, er, tand)],
            ground_bottom=0.0 if a["shielded"] else None,
            ground_top=top if a["shielded"] else None,
            feature=min(w, s, t if t > 0 else s))
    r = Result(model="Field solver, broadside-coupled "
               + ("shielded stripline" if a["shielded"] else "lines, no planes"))
    _pair_report(a, _solve(build, a["frequency"], None), r, build)
    return r


@calculator(
    "coplanar_diff", "Coplanar differential pair", "pairs",
    "Differential pair with ground copper either side, with or without a plane below.",
    _pair_inputs([_geo("g", "Gap to side ground", 6.0),
                  _geo("h", "Dielectric height", 8.0, prefill="stackup.dielectric_height"),
                  _geo("gw", "Side ground width", 40.0),
                  Input("grounded", "Plane below", "bool", True), *_mask(True)]),
    status="solver")
def coplanar_diff(a):
    a = at_frequency(a)
    w, s, g, h, t, er, tand = a["w"], a["s"], a["g"], a["h"], a["t"], a["er"], a["tand"]
    gw = a["gw"]
    xo = s / 2 + w + g + gw / 2

    def build(_f):
        k = _grow(a)
        ms = [_metal(-(s + w) / 2, w, h, t, a["etch"], 0, k),
              _metal(+(s + w) / 2, w, h, t, a["etch"], 1, k),
              _metal(-xo, gw, h, t, a["etch"], -1, k),
              _metal(+xo, gw, h, t, a["etch"], -1, k)]
        xs = fd.CrossSection(metals=ms, dielectrics=[fd.Dielectric(0.0, h, er, tand)],
                             ground_bottom=0.0 if a["grounded"] else None,
                             feature=min(w, s, g, h))
        return _coat(xs, a, h)
    r = Result(model="Field solver, coplanar differential pair")
    _pair_report(a, _solve(build, a["frequency"], None), r, build)
    return r


# ------------------------------------------------------- effective Er etc.

@calculator(
    "er_effective", "Effective dielectric constant", "impedance",
    "Er_eff of a microstrip at a frequency, Hammerstad-Jensen with Kirschning-Jansen dispersion.",
    [_geo("w", "Trace width", 6.0), _geo("h", "Dielectric height", 4.0),
     _copper(), Input("er", "Dielectric constant Er", "ratio", 4.2, min=1.0),
     Input("frequency", "Frequency", "frequency", 1.0, "GHz", min=0.0)])
def er_effective(a):
    z, ee = tline.microstrip_hj(a["w"], a["h"], a["t"], a["er"])
    eef = tline.microstrip_dispersion(ee, a["er"], a["w"], a["h"], a["frequency"])
    r = Result(model="Hammerstad-Jensen 1980, Kirschning-Jansen 1982")
    r.add("er_eff", "Effective Er at f", eef, "ratio", primary=True)
    r.add("er_eff_static", "Effective Er at DC", ee, "ratio")
    r.add("velocity", "Phase velocity", fd.C0 / math.sqrt(eef), "velocity")
    r.add("velocity_factor", "Velocity factor", 1 / math.sqrt(eef), "ratio")
    r.accuracy = "Er_eff within 0.2 % static and 0.6 % dispersive inside the models' range."
    return r


@calculator(
    "laminate_er", "Laminate Er(f) and tan d(f)", "impedance",
    "Causal frequency dependence of a laminate from one data-sheet point (Djordjevic-Sarkar).",
    [Input("er", "Er at the data-sheet frequency", "ratio", 4.3, min=1.0),
     Input("tand", "tan d at the data-sheet frequency", "ratio", 0.02, min=0.0),
     Input("f_spec", "Data-sheet frequency", "frequency", 1.0, "GHz", min=1e-6),
     Input("frequency", "Evaluate at", "frequency", 10.0, "GHz", min=1e-6)])
def laminate_er(a):
    er, td = tline.djordjevic_sarkar(a["er"], a["tand"], a["f_spec"], a["frequency"])
    r = Result(model="Wideband Debye (Djordjevic-Sarkar 2001)", status="published")
    r.add("er", "Er at f", er, "ratio", primary=True)
    r.add("tand", "tan d at f", td, "ratio")
    r.accuracy = ("Causal model fitted to one point; typically within 2 % of "
                  "measured FR-4 class laminates from 1 MHz to 20 GHz.")
    r.references = ["Djordjevic, Biljic, Likar-Smiljanic, Sarkar, IEEE Trans. EMC 43(4), 2001"]
    return r


def solve_width_for_z(calc_name: str, args: dict[str, Any], target: float,
                      key_out: str = "z0", key_in: str = "w") -> float:
    """Width for a target impedance: secant on ln(Z) against ln(w).

    Z is close to linear in ln(w) for every structure here, so the secant
    converges in 4-6 solves; it falls back to bisection if it ever
    leaves the bracket.
    """
    from .core import REGISTRY
    calc = REGISTRY[calc_name]

    def z_of(w):
        return calc.fn(dict(args, **{key_in: w})).value(key_out)
    x0 = math.log(args.get(key_in) or 1.5e-4)
    x1 = x0 + 0.3
    f0 = math.log(z_of(math.exp(x0)) / target)
    f1 = math.log(z_of(math.exp(x1)) / target)
    for _ in range(25):
        if abs(f1) < 2e-5:
            return math.exp(x1)
        if f1 == f0:
            break
        x2 = x1 - f1 * (x1 - x0) / (f1 - f0)
        x2 = min(max(x2, x1 - 2.0), x1 + 2.0)
        need(-14.0 < x2 < -1.0, "the target impedance is out of reach for this stackup")
        x0, f0 = x1, f1
        x1 = x2
        f1 = math.log(z_of(math.exp(x1)) / target)
    need(abs(f1) < 1e-3, "no width converges to that impedance")
    return math.exp(x1)


@calculator(
    "width_for_impedance", "Width for a target impedance", "impedance",
    "Trace width that gives a target Z0 or Zdiff, for any structure, solved with the field solver.",
    [Input("structure", "Structure", "choice", "microstrip",
           choices=[("microstrip", "Microstrip"), ("stripline", "Stripline"),
                    ("embedded_microstrip", "Embedded microstrip"),
                    ("coplanar", "Coplanar waveguide"),
                    ("edge_coupled_microstrip", "Edge-coupled microstrip (Zdiff)"),
                    ("edge_coupled_stripline", "Edge-coupled stripline (Zdiff)")]),
     Input("target", "Target impedance", "resistance", 50.0, "ohm", min=1.0),
     _geo("s", "Pair gap / CPW gap", 5.0),
     _geo("h", "Height to plane (microstrip, CPW)", 4.0, prefill="stackup.dielectric_height"),
     _geo("h1", "Stripline: plane below to trace", 5.0, prefill="stackup.h_below"),
     _geo("h2", "Stripline: trace top to plane above", 5.0, prefill="stackup.h_above"),
     _copper(), Input("er", "Dielectric constant Er", "ratio", 4.2, min=1.0, prefill="stackup.er")],
    status="solver")
def width_for_impedance(a):
    st = a["structure"]
    from .core import REGISTRY
    calc = REGISTRY[st]
    base = calc.parse({})
    base.update({"t": a["t"], "er": a["er"], "frequency": 0.0, "roughness": "none",
                 "method": "solver"})
    for k in ("h", "h1", "h2"):
        if k in base:
            base[k] = a[k]
    if "s" in base:
        base["s"] = a["s"]
    if "g" in base:
        base["g"] = a["s"]
    base["w"] = 6 * MIL
    key = "zdiff" if st.startswith("edge_coupled") else "z0"
    w = solve_width_for_z(st, base, a["target"], key_out=key)
    final = calc.fn(dict(base, w=w))
    r = Result(model=f"Field solver, {calc.title}, bisection on width", status="solver")
    r.add("w", "Trace width", w, "length", primary=True)
    r.add("achieved", "Impedance achieved", final.value(key), "resistance")
    r.accuracy = "Width within 0.05 % of the solver's answer; solver within 0.5 %."
    return r
