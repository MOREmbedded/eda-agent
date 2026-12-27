# SPDX-License-Identifier: Apache-2.0
"""Power tree planning: what each rail carries in every operating mode.

``model``: the tree as written (sources, converters, LDOs, series parts,
loads, modes), read and checked. ``solve``: voltages, currents and losses
per mode, typical and worst case, with the limits checked. ``diagram``:
the block diagram as SVG. ``ltp3``: LTpowerPlanner III files, both ways.
``draft``: a first tree from a compiled schematic.
"""

from .model import Tree, TreeError, load_tree
from .solve import solve_tree

__all__ = ["Tree", "TreeError", "load_tree", "solve_tree"]
