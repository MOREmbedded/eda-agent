# SPDX-License-Identifier: Apache-2.0
"""Where each box of a power tree goes: columns by distance from the
source, one row per branch end, loads together in the last column."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .model import Tree


@dataclass
class Box:
    id: str
    feed: str = ""                      # the rail it is drawn under
    rails: list[str] = field(default_factory=list)
    load: bool = False
    col: int = 0
    row: float = 0.0
    out_rows: list[float] = field(default_factory=list)


def boxes_of(tree: Tree, mode: Optional[str] = None) -> list[Box]:
    """The tree's parts as boxes. A part fed by different rails in
    different modes hangs under the rail of ``mode``, else of the first."""
    out = []
    for p in tree.parts:
        feed = p.feeds.get(mode or "") or next(iter(p.feeds.values()), "")
        out.append(Box(p.id, feed, list(p.rails), p.kind == "load"))
    return out


def place(boxes: list[Box]) -> tuple[int, int]:
    """Set col, row and out_rows on every box; returns (columns, rows).

    Every branch end and every unused output has a row of its own, so the
    line running to a box never passes behind another box.
    """
    kids: dict[str, list[Box]] = {}
    for b in boxes:
        kids.setdefault(b.feed, []).append(b)
    for group in kids.values():
        group.sort(key=lambda b: b.load)        # stable: regulators, then loads
    made = {r for b in boxes for r in b.rails}
    rows = 0

    def put(b: Box, col: int) -> float:
        nonlocal rows
        b.col = col
        b.out_rows = []
        for rail in b.rails:
            below = [put(k, col + 1) for k in kids.get(rail, [])]
            if below:
                b.out_rows.append((below[0] + below[-1]) / 2)
            else:
                b.out_rows.append(float(rows))
                rows += 1
        if not b.rails:
            b.row = float(rows)
            rows += 1
        else:
            b.row = (b.out_rows[0] + b.out_rows[-1]) / 2
        return b.row

    for b in boxes:
        if b.feed not in made:
            put(b, 0)
    last = 1 + max((b.col for b in boxes if not b.load), default=0)
    for b in boxes:
        if b.load:
            b.col = last
    return last + 1, rows
