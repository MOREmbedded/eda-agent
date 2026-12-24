# SPDX-License-Identifier: Apache-2.0
"""Numbers from simulated waveforms: averages, ripple, edges, margins.

LTspice chooses its own time step, so samples crowd round the edges. An
average over samples is then wrong (a pulse train measured that way can
read far from its true mean), and every average here is an integral over
time instead. Windows cut between samples by interpolation, as ``.MEAS``
does.
"""
from __future__ import annotations

import math

import numpy as np

from .errors import ValidationFailed
from .ltspice_raw import RawData, evaluate


def _finite(value) -> float | None:
    number = float(value)
    return number if math.isfinite(number) else None


def window(x: np.ndarray, y: np.ndarray, start: float | None,
           stop: float | None) -> tuple[np.ndarray, np.ndarray]:
    """The part of a rising axis between two values, its ends interpolated."""
    if len(x) == 0 or (start is None and stop is None):
        return x, y
    low = x[0] if start is None else start
    high = x[-1] if stop is None else stop
    if high <= low:
        raise ValidationFailed("the window must end after it starts")
    if high < x[0] or low > x[-1]:
        raise ValidationFailed(f"the window {low:g} to {high:g} is outside the data, "
                               f"which runs {x[0]:g} to {x[-1]:g}")
    low, high = max(low, x[0]), min(high, x[-1])
    inside = (x > low) & (x < high)
    edge = np.interp([low, high], x, y)
    return (np.concatenate(([low], x[inside], [high])),
            np.concatenate((edge[:1], y[inside], edge[1:])))


def _crossings(x, y, level) -> tuple[np.ndarray, np.ndarray]:
    """Where y rises and falls through a level."""
    below = y < level
    at = np.flatnonzero(below[1:] != below[:-1])
    if len(at) == 0:
        return np.array([]), np.array([])
    where = x[at] + (level - y[at]) / (y[at + 1] - y[at]) * (x[at + 1] - x[at])
    return where[below[at]], where[~below[at]]


def time_numbers(x: np.ndarray, y: np.ndarray) -> dict:
    """Integral statistics of a transient trace."""
    low, high = int(np.argmin(y)), int(np.argmax(y))
    out = {"min": _finite(y[low]), "at_min": _finite(x[low]),
           "max": _finite(y[high]), "at_max": _finite(x[high]),
           "peak_to_peak": _finite(y[high] - y[low]),
           "first": _finite(y[0]), "last": _finite(y[-1])}
    span = x[-1] - x[0]
    if span > 0:
        dt, a, b = np.diff(x), y[:-1], y[1:]
        mean = float(np.sum(dt * (a + b)) / 2 / span)
        # The exact integral of a squared straight line between two samples.
        square = float(np.sum(dt * (a * a + a * b + b * b)) / 3 / span)
        out.update(average=_finite(mean), rms=_finite(math.sqrt(max(square, 0.0))),
                   ac_rms=_finite(math.sqrt(max(square - mean * mean, 0.0))))
        middle = (y[low] + y[high]) / 2
        if y[high] > y[low]:
            rising, falling = _crossings(x, y, middle)
            if len(rising) >= 3:
                period = float(np.mean(np.diff(rising)))
                out["frequency"] = _finite(1 / period)
                after = np.searchsorted(falling, rising[:-1], side="right")
                if after.max(initial=0) < len(falling):
                    width = falling[after] - rising[:-1]
                    out["duty"] = _finite(float(np.mean(width)) / period)
    return out


def step_response(x: np.ndarray, y: np.ndarray, band: float = 0.02) -> dict:
    """Rise, overshoot and settling of a trace that moves to a new level.

    The final value is the average of the last tenth of the window, so ripple
    does not decide it.
    """
    span = x[-1] - x[0]
    if span <= 0:
        return {"note": "a single point has no step response"}
    start = float(y[0])
    tail_x, tail_y = window(x, y, x[-1] - span / 10, None)
    final = time_numbers(tail_x, tail_y)["average"]
    move = final - start
    scale = max(float(np.max(np.abs(y))), 1e-300)
    if abs(move) < 1e-6 * scale:
        return {"initial": start, "final": final, "note": "the trace does not move"}
    unit = (y - start) / move                       # 0 at the start, 1 at the end
    out: dict = {"initial": start, "final": final}
    tenth, ninety = _crossings(x, unit, 0.1)[0], _crossings(x, unit, 0.9)[0]
    if len(tenth) and len(ninety) and ninety[0] > tenth[0]:
        out["rise_time_10_90"] = float(ninety[0] - tenth[0])
    out["overshoot_percent"] = max(0.0, (float(np.max(unit)) - 1) * 100)
    out["undershoot_percent"] = max(0.0, -float(np.min(unit)) * 100)
    outside = np.flatnonzero(np.abs(unit - 1) > band)
    if len(outside) == 0:
        out["settling_time"] = 0.0
    elif outside[-1] + 1 < len(x):
        k = outside[-1]
        a, b = abs(unit[k] - 1), abs(unit[k + 1] - 1)
        out["settling_time"] = float(x[k] + (a - band) / (a - b) * (x[k + 1] - x[k]) - x[0])
    else:
        out["settling_time"] = None
        out["note"] = f"still outside +/-{band * 100:g} % at the end of the window"
    out["settling_band_percent"] = band * 100
    return out


def frequency_numbers(f: np.ndarray, y: np.ndarray, loop_gain: bool = False) -> dict:
    """Gain, bandwidth and, for a loop gain, the stability margins."""
    from ..sim.ngspice import stability_margins
    size = np.maximum(np.abs(y), 1e-300)
    db = 20 * np.log10(size)
    top = int(np.argmax(db))
    out = {"gain_db_first": _finite(db[0]), "gain_db_last": _finite(db[-1]),
           "gain_db_max": _finite(db[top]), "at_max": _finite(f[top])}
    down = db - (db[top] - 10 * math.log10(2))
    after = np.flatnonzero(down[top:] < 0)
    before = np.flatnonzero(down[:top + 1] < 0)

    def between(i: int, j: int) -> float:
        part = down[i] / (down[i] - down[j])
        return float(math.exp(math.log(f[i]) + part * (math.log(f[j]) - math.log(f[i]))))

    if f[0] > 0:
        out["f_3db_high"] = between(top + after[0] - 1, top + after[0]) if len(after) else None
        out["f_3db_low"] = between(before[-1], before[-1] + 1) if len(before) else None
        if loop_gain:
            out["loop"] = stability_margins(f.tolist(), np.asarray(y, complex).tolist())
    return out


def _axis_kind(raw: RawData) -> str:
    if not raw.has_axis:
        return "point"
    if raw.is_complex:
        return "frequency"
    return "time" if "transient" in raw.plotname.lower() else "sweep"


def measure(raw: RawData, expression: str, start: float | None = None,
            stop: float | None = None, step: int | None = None,
            settle_band: float = 0.02, response: bool = False,
            loop_gain: bool = False) -> list[dict]:
    """The numbers for one trace or expression, one entry per .STEP run."""
    values, kind = evaluate(raw, expression), _axis_kind(raw)
    if step is not None and not 1 <= step <= raw.steps:
        raise ValidationFailed(f"step must be 1 to {raw.steps}")
    out = []
    for n, (a, b) in enumerate(raw.bounds, start=1):
        if step is not None and n != step:
            continue
        x, y = raw.axis[a:b], values[a:b]
        entry: dict = {"step": n}
        if kind == "point":
            entry["value"] = _finite(np.real(y[0]))
        elif kind == "frequency":
            x, y = window(x, y, start, stop)
            entry.update(frequency_numbers(x, y, loop_gain))
        else:
            y = np.real(y)
            if x[-1] < x[0]:                         # a sweep that runs down
                x, y = x[::-1], y[::-1]
            x, y = window(x, y, start, stop)
            if kind == "time":
                entry.update(time_numbers(x, y))
                if response:
                    entry["step_response"] = step_response(x, y, settle_band)
            else:
                low, high = int(np.argmin(y)), int(np.argmax(y))
                entry.update(min=_finite(y[low]), at_min=_finite(x[low]),
                             max=_finite(y[high]), at_max=_finite(x[high]),
                             first=_finite(y[0]), last=_finite(y[-1]))
        out.append(entry)
    return out


def worst_case(rows: list[dict]) -> dict:
    """Across .STEP runs: the extreme of each number and the step it came from."""
    out = {}
    for key, pick in (("max", max), ("min", min), ("peak_to_peak", max), ("rms", max),
                      ("average", max), ("average", min), ("value", max), ("value", min),
                      ("gain_db_max", max), ("f_3db_high", min)):
        found = [r for r in rows if r.get(key) is not None]
        if not found:
            continue
        row = pick(found, key=lambda r: r[key])
        label = f"{'highest' if pick is max else 'lowest'}_{key}"
        out[label] = {"value": row[key], "step": row["step"],
                      **({"parameters": row["parameters"]} if "parameters" in row else {})}
    return out


def thin(y: np.ndarray, limit: int) -> np.ndarray:
    """Indices of at most ``limit`` points that keep every bucket's extremes.

    Taking each n-th sample hides switching spikes and ripple peaks; the
    smallest and the largest sample of each bucket keep them.
    """
    n = len(y)
    if n <= limit:
        return np.arange(n)
    if limit < 4:
        return np.unique(np.linspace(0, n - 1, limit).astype(int))
    size = np.abs(y) if np.iscomplexobj(y) else y
    edges = np.linspace(1, n - 1, (limit - 2) // 2 + 1).astype(int)
    keep = [0, n - 1]
    for a, b in zip(edges[:-1], edges[1:]):
        if b > a:
            part = size[a:b]
            keep += [a + int(np.argmin(part)), a + int(np.argmax(part))]
    return np.unique(keep)


def trace(raw: RawData, name: str, max_points: int = 2000, step: int = 1,
          start: float | None = None, stop: float | None = None) -> dict:
    """One trace or expression of one .STEP run, thinned for reading."""
    if raw.points == 0:
        raise ValidationFailed("the raw file holds no points")
    if not 1 <= step <= raw.steps:
        raise ValidationFailed(f"step must be 1 to {raw.steps}")
    a, b = raw.bounds[step - 1]
    values = evaluate(raw, name)[a:b]
    if not raw.has_axis:
        return {"name": name, "step": step, "value": _finite(np.real(values[0]))}
    x = raw.axis[a:b]
    if len(x) > 1 and x[-1] > x[0]:
        x, values = window(x, values, start, stop)
    kinds = dict((n.lower(), k) for n, k in raw.variables)
    pick = thin(values, max_points)
    out = {"name": name, "type": kinds.get(name.lower(), "expression"), "step": step,
           "points_total": len(x), "points_returned": len(pick),
           "stats": measure(raw, name, start, stop, step)[0],
           "x": x[pick].tolist()}
    if np.iscomplexobj(values):
        size = np.maximum(np.abs(values[pick]), 1e-300)
        out["mag_db"] = (20 * np.log10(size)).tolist()
        out["phase_deg"] = np.degrees(np.unwrap(np.angle(values)))[pick].tolist()
    else:
        out["y"] = values[pick].tolist()
    return out
