# SPDX-License-Identifier: Apache-2.0
"""Read LTspice waveform files (.raw), binary or ASCII, and evaluate traces.

LTspice writes a text header, in UTF-16 or in a single-byte encoding, and
then the samples, point by point:

* real data: the axis as a 64-bit float, every other trace as a 32-bit one,
  or all of them as 64-bit floats when the flags say ``double``;
* complex data (AC): each value as two 64-bit floats, the axis too;
* ``fastaccess`` files hold the same numbers trace by trace.

The layout is taken from the flags and then checked against the file size.
A run that was cut short is read up to its last whole point and marked
``truncated``. LTspice marks some compressed transient points with a
negative time, so the time axis is read as a magnitude.

Large files stay on disk: ``read_raw`` maps the file and copies out only the
traces somebody asks for.

A ``.STEP`` run is one file with the steps end to end. ``step_bounds`` finds
where each begins, so nothing here mixes two steps in one number.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .errors import NotFound, ValidationFailed

_TRANSIENT = re.compile(r"transient", re.I)
#: Analyses whose raw file has no swept axis: every variable is a result.
_NO_AXIS = re.compile(r"operating point|transfer function", re.I)


@dataclass
class RawData:
    """One analysis: its variables and an array of samples per variable."""
    plotname: str
    flags: str
    variables: list[tuple[str, str]]      # (name, kind)
    values: Sequence                      # one numpy array per variable, read on demand
    truncated: bool = False
    command: str = ""
    bounds: list[tuple[int, int]] = field(default_factory=list)
    _axis: np.ndarray | None = None

    @property
    def steps(self) -> int:
        return len(self.bounds)

    @property
    def points(self) -> int:
        return len(self.axis)

    @property
    def has_axis(self) -> bool:
        return not _NO_AXIS.search(self.plotname)

    @property
    def is_complex(self) -> bool:
        return "complex" in self.flags.lower()

    @property
    def axis(self) -> np.ndarray:
        """The swept quantity, always real (a frequency is stored complex)."""
        if self._axis is None:
            first = np.asarray(self.values[0])
            first = first.real if np.iscomplexobj(first) else first
            self._axis = np.abs(first) if _TRANSIENT.search(self.plotname) else first
        return self._axis

    def names(self) -> list[str]:
        return [name for name, _kind in self.variables]


# ------------------------------------------------------------------ header
def _header_end(blob: bytes) -> tuple[int, str, bool]:
    """(offset of the data, header encoding, data is binary)."""
    wide = blob[:2] == b"\xff\xfe" or blob[1:2] == b"\x00"
    encoding = "utf-16-le" if wide else "latin-1"
    for word, binary in (("Binary:", True), ("Values:", False)):
        for ending in ("\r\n", "\n"):
            mark = ("\n" + word + ending).encode(encoding)
            at = blob.find(mark)
            if at >= 0:
                return at + len(mark), encoding, binary
    raise ValidationFailed("not an LTspice raw file: no Binary: or Values: section")


def _parse_header(text: str) -> tuple[dict[str, str], list[tuple[str, str]]]:
    header: dict[str, str] = {}
    variables: list[tuple[str, str]] = []
    lines = text.lstrip("\ufeff").splitlines()
    for n, line in enumerate(lines):
        if line.startswith("Variables:"):
            count = int(header.get("No. Variables", "0"))
            for row in lines[n + 1:n + 1 + count]:
                cells = row.split("\t") if "\t" in row else row.split()
                cells = [c.strip() for c in cells if c.strip()]
                if len(cells) < 2:
                    raise ValidationFailed("raw file has a malformed variable list")
                variables.append((cells[1], cells[2] if len(cells) > 2 else ""))
            break
        key, colon, value = line.partition(":")
        if colon:
            header[key.strip()] = value.strip()
    if not variables or len(variables) != int(header.get("No. Variables", "0")):
        raise ValidationFailed("raw file has no complete Variables section")
    return header, variables


# -------------------------------------------------------------------- data
def _layouts(flags: str, count: int) -> list[tuple[str, str]]:
    """(axis type, trace type) candidates, the one the flags state first."""
    if "complex" in flags:
        return [("<c16", "<c16")]
    mixed, double, single = ("<f8", "<f4"), ("<f8", "<f8"), ("<f4", "<f4")
    return [double, mixed, single] if "double" in flags else [mixed, double, single]


class _Columns(Sequence):
    """The traces of a binary file, each copied out when it is read."""

    def __init__(self, blob, offset: int, points: int, axis: str, trace: str,
                 count: int, by_trace: bool):
        self._blob, self._offset, self._points = blob, offset, points
        self._kinds = [np.dtype(axis if n == 0 else trace) for n in range(count)]
        self._by_trace = by_trace

    def __len__(self) -> int:
        return len(self._kinds)

    def __getitem__(self, n: int) -> np.ndarray:
        kind = self._kinds[n]
        before = sum(k.itemsize for k in self._kinds[:n])
        width = sum(k.itemsize for k in self._kinds)
        if self._by_trace:
            view = np.frombuffer(self._blob, kind, self._points,
                                 self._offset + self._points * before)
        else:
            view = np.ndarray((self._points,), kind, self._blob, self._offset + before,
                              (width,))
        return view.astype(np.complex128 if kind.kind == "c" else np.float64)


def _read_binary(blob, offset: int, header: dict[str, str], count: int):
    flags = header.get("Flags", "").lower()
    points = int(header.get("No. Points", "0"))
    size = len(blob) - offset
    chosen = None
    for axis, trace in _layouts(flags, count):
        width = np.dtype(axis).itemsize + (count - 1) * np.dtype(trace).itemsize
        if points * width == size:
            chosen = (axis, trace, width)
            break
    truncated = chosen is None
    if chosen is None:
        axis, trace = _layouts(flags, count)[0]
        width = np.dtype(axis).itemsize + (count - 1) * np.dtype(trace).itemsize
        if "fastaccess" in flags:
            raise ValidationFailed("the raw file's size does not match its header")
        points = min(points, size // width) if points else size // width
        chosen = (axis, trace, width)
    return _Columns(blob, offset, points, chosen[0], chosen[1], count,
                    "fastaccess" in flags), truncated


def _read_ascii(text: str, header: dict[str, str], count: int):
    complex_ = "complex" in header.get("Flags", "").lower()
    points = int(header.get("No. Points", "0"))
    try:
        cells = np.array(text.replace(",", " ").split() if complex_ else text.split(),
                         dtype=np.float64)
    except ValueError as exc:
        raise ValidationFailed(f"raw file holds a value that is not a number: {exc}") from exc
    width = 1 + count * (2 if complex_ else 1)       # each point starts with its index
    whole = min(points, len(cells) // width)
    table = cells[:whole * width].reshape(whole, width)[:, 1:]
    if complex_:
        table = table[:, 0::2] + 1j * table[:, 1::2]
    return [table[:, n].copy() for n in range(count)], whole < points


def step_bounds(axis: np.ndarray, plotname: str, flags: str,
                has_axis: bool = True) -> list[tuple[int, int]]:
    """Start and end index of each .STEP run in a file."""
    n = len(axis)
    if n == 0:
        return []
    if "stepped" not in flags.lower():
        return [(0, n)]
    if not has_axis:
        return [(k, k + 1) for k in range(n)]
    if _TRANSIENT.search(plotname):
        starts = np.flatnonzero(axis[1:] < axis[:-1]) + 1     # time runs back only there
    else:
        # A sweep may run up or down, but each step starts at the same value.
        starts = np.flatnonzero(np.isclose(axis[1:], axis[0], rtol=1e-9, atol=0)) + 1
    edges = [0, *starts.tolist(), n]
    return list(zip(edges[:-1], edges[1:]))


def _build(header, variables, values, truncated) -> RawData:
    raw = RawData(header.get("Plotname", ""), header.get("Flags", ""), variables, values,
                  truncated, header.get("Command", ""))
    raw.bounds = step_bounds(raw.axis, raw.plotname, raw.flags, raw.has_axis)
    return raw


def read_raw(path: Path) -> RawData:
    """Any LTspice .raw file, binary or ASCII."""
    path = Path(path)
    with path.open("rb") as handle:
        head = handle.read(1 << 20)
        while True:
            try:
                offset, encoding, binary = _header_end(head)
                break
            except ValidationFailed:
                more = handle.read(1 << 22)
                if not more or len(head) > 1 << 26:
                    raise
                head += more
    header, variables = _parse_header(head[:offset].decode(encoding, errors="replace"))
    if binary:
        blob = np.memmap(path, np.uint8, "r") if path.stat().st_size > offset else b""
        values, truncated = _read_binary(blob, offset, header, len(variables))
    else:
        text = path.read_bytes()[offset:].decode(encoding, errors="replace")
        values, truncated = _read_ascii(text, header, len(variables))
    return _build(header, variables, values, truncated)


def parse_raw_ascii(text: str) -> RawData:
    """An ASCII raw file already read as text."""
    head, mark, body = text.replace("\r\n", "\n").partition("\nValues:")
    if not mark:
        raise ValidationFailed("binary .raw file: pass its path instead of its text"
                               if "\nBinary:" in text.replace("\r\n", "\n")
                               else "raw file has no Values section")
    header, variables = _parse_header(head)
    values, truncated = _read_ascii(body, header, len(variables))
    return _build(header, variables, values, truncated)


# ------------------------------------------------------------- expressions
_NUMBER = re.compile(r"(\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?)(meg|[tgkmunpf])?", re.I)
_SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9,
          "p": 1e-12, "f": 1e-15, "": 1.0}
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_.#$]*")
_FUNCTIONS = {
    "abs": np.abs, "mag": np.abs, "re": np.real, "im": np.imag, "sqrt": np.sqrt,
    "db": lambda v: 20 * np.log10(np.maximum(np.abs(v), 1e-300)),
    "ph": lambda v: np.degrees(np.angle(v)),
}
_MAX_DEPTH = 40


class _Expression:
    """Trace arithmetic as LTspice's waveform viewer writes it.

    ``V(out)``, ``V(a,b)``, ``-V(in)*I(Vin)``, ``db(V(out)/V(in))``. A small
    parser of its own: the text may come from a model, so it is never
    handed to eval.
    """

    def __init__(self, raw: RawData, text: str):
        self.raw, self.text, self.at, self.depth = raw, text, 0, 0
        self.index = {name.lower(): n for n, (name, _k) in enumerate(raw.variables)}

    def fail(self, why: str) -> ValidationFailed:
        return ValidationFailed(f"cannot read expression {self.text!r}: {why}")

    def peek(self) -> str:
        while self.at < len(self.text) and self.text[self.at].isspace():
            self.at += 1
        return self.text[self.at:self.at + 1]

    def value(self):
        out = self.sum()
        if self.peek():
            raise self.fail(f"unexpected {self.text[self.at:]!r}")
        return out

    def sum(self):
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise self.fail("nested too deeply")
        left = self.product()
        while self.peek() in ("+", "-"):
            sign = self.text[self.at]
            self.at += 1
            right = self.product()
            left = left + right if sign == "+" else left - right
        self.depth -= 1
        return left

    def product(self):
        left = self.unary()
        while self.peek() in ("*", "/"):
            sign = self.text[self.at]
            if self.text[self.at:self.at + 2] == "**":
                break
            self.at += 1
            right = self.unary()
            left = left * right if sign == "*" else left / right
        return left

    def unary(self):
        sign = 1
        while self.peek() in ("+", "-"):
            sign = -sign if self.text[self.at] == "-" else sign
            self.at += 1
        base = self.atom()
        if self.peek() and self.text[self.at:self.at + 2] == "**":
            self.at += 2
            base = base ** self.exponent()
        return sign * base

    def exponent(self) -> float:
        sign = 1
        if self.peek() == "-":
            sign, self.at = -1, self.at + 1
        self.peek()
        hit = _NUMBER.match(self.text, self.at)
        if not hit:
            raise self.fail("an exponent must be a number")
        self.at = hit.end()
        return sign * float(hit.group(1)) * _SCALE[(hit.group(2) or "").lower()]

    def atom(self):
        ch = self.peek()
        if ch == "(":
            self.at += 1
            inside = self.sum()
            if self.peek() != ")":
                raise self.fail("missing )")
            self.at += 1
            return inside
        hit = _NUMBER.match(self.text, self.at)
        if hit:
            self.at = hit.end()
            return float(hit.group(1)) * _SCALE[(hit.group(2) or "").lower()]
        word = _WORD.match(self.text, self.at)
        if not word:
            raise self.fail(f"unexpected {ch!r}" if ch else "it ends too early")
        name, self.at = word.group(0), word.end()
        if self.text[self.at:self.at + 1] != "(":
            return self.trace(name)
        close = self.text.find(")", self.at)
        inner = self.text[self.at + 1:close] if close > 0 else ""
        whole = f"{name}({inner})".replace(" ", "")
        if close > 0 and whole.lower() in self.index:
            self.at = close + 1
            return self.trace(whole)
        if name.lower() == "v" and close > 0:
            self.at = close + 1
            nodes = [n.strip() for n in inner.split(",")]
            if len(nodes) == 2:
                return self.node(nodes[0]) - self.node(nodes[1])
            return self.node(inner)
        if name.lower() in _FUNCTIONS:
            self.at += 1
            inside = self.sum()
            if self.peek() != ")":
                raise self.fail("missing )")
            self.at += 1
            return _FUNCTIONS[name.lower()](inside)
        return self.trace(whole)

    def node(self, name: str):
        return 0.0 if name in ("0", "") or name.lower() == "gnd" else self.trace(f"V({name})")

    def trace(self, name: str):
        at = self.index.get(name.lower())
        if at is None:
            raise NotFound(f"trace {name} not in raw file",
                           details={"available": self.raw.names()[:200]})
        return self.raw.axis if at == 0 and self.raw.has_axis else self.raw.values[at]


def evaluate(raw: RawData, expression: str) -> np.ndarray:
    """A trace, or arithmetic on traces, for every point of the file."""
    text = str(expression or "").strip()
    if not text or len(text) > 500:
        raise ValidationFailed("give a trace name or an expression of up to 500 characters")
    with np.errstate(all="ignore"):
        out = _Expression(raw, text).value()
    return np.broadcast_to(np.asarray(out), (raw.points,))
