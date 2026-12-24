# SPDX-License-Identifier: Apache-2.0
"""Draw simulated waveforms to a PNG.

One panel per quantity, never two scales on one axis: volts, amperes and
expressions each get their own, over a shared time or frequency axis. AC
results get a gain panel and a phase panel.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .errors import ValidationFailed
from .ltspice_measure import thin, window
from .ltspice_raw import RawData, evaluate
from .spice_values import format_value

_LINES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
_INK, _SOFT, _GRID, _PAPER = "#191919", "#666666", "#e4e4e4", "#ffffff"
_SCALE = 2                        # drawn double size, then reduced, for smooth lines
MAX_LINES = len(_LINES)


def _font(size: int):
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def ticks(low: float, high: float, count: int = 6, turn: bool = False) -> list[float]:
    """Round numbers covering a range; ``turn`` for degrees."""
    if not high > low:
        return [low]
    raw = (high - low) / count
    base = 10 ** math.floor(math.log10(raw))
    if turn and raw > 5:
        step = next((m for m in (15, 30, 45, 90, 180) if m >= raw), 360)
        return [k * step for k in range(math.ceil(low / step), math.floor(high / step) + 1)]
    step = next(m * base for m in (1, 2, 5, 10) if m * base >= raw * 0.999)
    first = math.ceil(low / step - 1e-9)
    return [k * step for k in range(first, math.floor(high / step + 1e-9) + 1)]


def _label(value: float, unit: str) -> str:
    text = "0" if abs(value) < 1e-18 else format_value(float(f"{value:.6g}"))
    return f"{text.replace('Meg', 'M')}{unit}"


def _unit(raw: RawData, name: str) -> str:
    kinds = {n.lower(): k.lower() for n, k in raw.variables}
    kind = kinds.get(name.lower().replace(" ", ""), "")
    if "voltage" in kind or name.lower().startswith("v(") and name.count("(") == 1 \
            and name.endswith(")"):
        return "V"
    return "A" if "current" in kind else ""


def draw(raw: RawData, names: list[str], path: Path, start: float | None = None,
         stop: float | None = None, step_labels: list[str] | None = None,
         title: str = "", width: int = 1400, panel_height: int = 300) -> dict:
    """Write the PNG; returns what was drawn and what did not fit."""
    if not raw.has_axis or raw.points < 2:
        raise ValidationFailed("there is no waveform to draw: the file holds single values")
    if not names:
        raise ValidationFailed("name at least one trace")
    log_axis = raw.is_complex or "log" in raw.flags.lower()
    panels: dict[str, list] = {}
    drawn, left_out = 0, 0
    for name in names:
        values = evaluate(raw, name)
        for n, (a, b) in enumerate(raw.bounds):
            if drawn >= MAX_LINES:
                left_out += 1
                continue
            x, y = raw.axis[a:b], values[a:b]
            if len(x) > 1 and x[-1] > x[0]:
                x, y = window(x, y, start, stop)
            if log_axis:
                x, y = x[x > 0], y[x > 0]
            if len(x) < 2:
                continue
            tag = name
            if raw.steps > 1:
                tag += "  " + (step_labels[n] if step_labels and n < len(step_labels)
                               else f"step {n + 1}")
            color = _LINES[drawn]
            if np.iscomplexobj(y):
                db = 20 * np.log10(np.maximum(np.abs(y), 1e-300))
                turn = np.degrees(np.unwrap(np.angle(y)))
                panels.setdefault("Gain|dB", []).append((tag, x, db, color))
                panels.setdefault("Phase|\u00b0", []).append((tag, x, turn, color))
            else:
                unit = _unit(raw, name)
                key = {"V": "Voltage|V", "A": "Current|A"}.get(unit, f"{name}|")
                panels.setdefault(key, []).append((tag, x, y, color))
            drawn += 1
    if not panels:
        raise ValidationFailed("nothing falls inside the window")

    s = _SCALE
    left, right, top, bottom = 90 * s, 40 * s, (44 if title else 16) * s, 56 * s
    w = width * s
    font, small = _font(14 * s), _font(12 * s)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))

    def rows(series) -> list[list]:
        """The legend, wrapped to the panel's width."""
        out, used = [[]], 0
        for item in series:
            wide = probe.textlength(item[0], font=small) + 46 * s
            if out[-1] and used + wide > w - left - right:
                out.append([])
                used = 0
            out[-1].append((item, wide))
            used += wide
        return out

    legends = {k: rows(v) for k, v in panels.items()}
    heads = {k: (26 + 20 * len(v)) * s for k, v in legends.items()}
    height = top + bottom + sum(heads.values()) + len(panels) * panel_height * s
    image = Image.new("RGB", (w, height), _PAPER)
    pen = ImageDraw.Draw(image)
    if title:
        pen.text((left, 12 * s), title[:120], fill=_INK, font=_font(17 * s))

    x_low = min(float(x[0]) for v in panels.values() for _t, x, _y, _c in v)
    x_high = max(float(x[-1]) for v in panels.values() for _t, x, _y, _c in v)
    if x_low > x_high:
        x_low, x_high = x_high, x_low
    if log_axis:
        lo, hi = math.log10(x_low), math.log10(x_high)
        marks = [10.0 ** e for e in range(math.ceil(lo - 1e-9), math.floor(hi + 1e-9) + 1)]
        if len(marks) < 2:
            marks = [x_low, x_high]
    else:
        lo, hi, marks = x_low, x_high, ticks(x_low, x_high, 8)
    axis_name, axis_kind = raw.variables[0]
    x_unit = {"time": "s", "frequency": "Hz", "voltage": "V"}.get(axis_kind.lower(), "")
    if axis_name.lower() == "frequency":
        x_unit = "Hz"

    def across(value):
        value = np.log10(value) if log_axis else np.asarray(value)
        return left + (value - lo) / ((hi - lo) or 1) * (w - left - right)

    y_at = top
    for key, series in panels.items():
        heading, unit = key.split("|")
        if not (len(series) == 1 and series[0][0] == heading):   # its legend says the same
            pen.text((left, y_at), heading, fill=_INK, font=font)
        y_at += 24 * s
        for row in legends[key]:
            x_at = left
            for (tag, _x, _y, color), wide in row:
                pen.line([(x_at, y_at + 8 * s), (x_at + 18 * s, y_at + 8 * s)], fill=color,
                         width=3 * s)
                pen.text((x_at + 24 * s, y_at), tag, fill=_SOFT, font=small)
                x_at += wide
            y_at += 20 * s
        y_at += 2 * s
        finite = [y[np.isfinite(y)] for _t, _x, y, _c in series]
        low = min((float(y.min()) for y in finite if len(y)), default=0.0)
        high = max((float(y.max()) for y in finite if len(y)), default=1.0)
        room = (high - low) * 0.06 or abs(high) * 0.05 or 1.0
        low, high = low - room, high + room
        floor = y_at + (panel_height - 14) * s

        def down(value, low=low, high=high, floor=floor, head=y_at):
            return floor - (value - low) / (high - low) * (floor - head)

        for value in ticks(low, high, 5, unit == "\u00b0"):
            at = float(down(value))
            pen.line([(left, at), (w - right, at)], fill=_GRID, width=s)
            text = _label(value, unit)
            pen.text((left - 10 * s - pen.textlength(text, font=small), at - 8 * s), text,
                     fill=_SOFT, font=small)
        for value in marks:
            at = float(across(value))
            pen.line([(at, y_at), (at, floor)], fill=_GRID, width=s)
        for _tag, x, y, color in series:
            keep = thin(y, 4000)
            y = np.nan_to_num(y[keep], nan=low, posinf=high, neginf=low)
            pen.line(list(zip(across(x[keep]).tolist(), down(y).tolist())), fill=color,
                     width=2 * s, joint="curve")
        y_at = floor + 14 * s
    for value in marks:
        text = _label(value, x_unit)
        pen.text((float(across(value)) - pen.textlength(text, font=small) / 2, y_at - 8 * s),
                 text, fill=_SOFT, font=small)
    pen.text((left, y_at + 14 * s), axis_name.capitalize(), fill=_SOFT, font=small)
    image = image.resize((width, height // s), Image.LANCZOS)
    image.save(path)
    out = {"image": str(path), "width": width, "height": height // s,
           "lines_drawn": drawn, "panels": [k.split("|")[0] for k in panels]}
    if left_out:
        out["lines_left_out"] = left_out
        out["note"] = f"a plot holds {MAX_LINES} lines; name fewer traces or pick one step"
    return out
