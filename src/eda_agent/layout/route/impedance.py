# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 George Saliba <george.saliba@salitronic.com>
"""Impedance on the board's own stack, for the brief and the review.

The AI gives a net its target impedance (single-ended, or differential with
the pair's gap); the brief check tells it the width each layer needs, and
the review measures every routed piece at its width on its layer. The
numbers come from the field solver behind the impedance calculators
(engineering/toolkit/line.py), so all of them give one answer.

An outer copper layer is a microstrip over the dielectric beneath it, under
the stack's solder mask (a typical one where the stack gives none); an
inner one a stripline between the two next to it, each with its own height
and constant, centred or not.
Copper layers of the stack are matched to the board's in order, top down.
"""

from __future__ import annotations

from typing import Optional

from ...engineering.toolkit import line as solver
from ...units import OZ_TO_MILS
from ..model import LayoutBoard


def geometry(board: LayoutBoard) -> dict[str, dict]:
    """Copper layer name -> {geometry, h, er, oz}, with the solder mask of an
    outer layer {mask, mask_er} and each side of an inner one {h_below,
    er_below, h_above, er_above}; a layer whose dielectric the stack does
    not give is left out."""
    stack = board.meta.get("stack") or []
    copper = [i for i, l in enumerate(stack) if l["kind"] == "copper"]
    masks = board.meta.get("solder_mask") or {}
    names = board.copper_layers()
    if not copper or len(copper) != len(names):
        return {}
    out: dict[str, dict] = {}
    for k, (i, name) in enumerate(zip(copper, names)):
        oz = stack[i]["thickness"] / OZ_TO_MILS if stack[i]["thickness"] > 0 else 1.0
        above = stack[i - 1] if i > 0 and stack[i - 1]["kind"] == "dielectric" else None
        below = stack[i + 1] if i + 1 < len(stack) and stack[i + 1]["kind"] == "dielectric" else None
        outer = k == 0 or k == len(copper) - 1
        if outer:
            d = below if k == 0 else above
            if d and d["thickness"] > 0 and d["er"] > 0:
                out[name] = {"geometry": "microstrip", "h": d["thickness"], "er": d["er"],
                             "oz": oz}
                m = masks.get("top" if k == 0 else "bottom") or {}
                out[name].update(mask=m.get("thickness", solver.MASK_MILS),
                                 mask_er=m.get("er", solver.MASK_ER))
        elif above and below and min(above["thickness"], below["thickness"]) > 0 \
                and min(above["er"], below["er"]) > 0:
            b = above["thickness"] + below["thickness"] + stack[i]["thickness"]
            er = ((above["er"] * above["thickness"] + below["er"] * below["thickness"])
                  / (above["thickness"] + below["thickness"]))
            out[name] = {"geometry": "stripline", "h": b, "er": er, "oz": oz,
                         "h_below": below["thickness"], "er_below": below["er"],
                         "h_above": above["thickness"], "er_above": above["er"]}
    return out


def _line(geo: dict) -> solver.Line:
    t = geo["oz"] * OZ_TO_MILS
    if geo["geometry"] == "microstrip":
        return solver.Line("microstrip", h=geo["h"], er=geo["er"], t=t,
                           mask=geo.get("mask", solver.MASK_MILS),
                           mask_er=geo.get("mask_er", solver.MASK_ER))
    half = (geo["h"] - t) / 2.0
    return solver.Line("stripline", h=geo.get("h_below", half), er=geo.get("er_below", geo["er"]),
                       t=t, h2=geo.get("h_above", half), er2=geo.get("er_above", geo["er"]))


def z0(geo: dict, width: float, gap: Optional[float] = None) -> Optional[float]:
    """The impedance of a ``width`` track on the layer ``geo`` describes:
    single-ended, or differential with ``gap``. None where the solver takes
    the cross-section for impossible."""
    if width <= 0:
        return None
    try:
        got = solver.impedance(_line(geo), width, gap or None)
    except ValueError:
        return None
    return got["zdiff"] if gap else got["z0"]


def width_for(geo: dict, target: float, gap: Optional[float] = None) -> Optional[float]:
    """The width that gives ``target`` ohms on the layer, or None if none can."""
    try:
        w = solver.width_for(_line(geo), target, gap or None)
    except ValueError:
        return None
    return None if w is None else round(w, 2)


__all__ = ["geometry", "z0", "width_for"]
