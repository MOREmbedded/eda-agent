# SPDX-License-Identifier: Apache-2.0
"""The calculators tab: its drawings and input groups name real inputs.

The page draws each calculator from its inputs and ties every dimension
line to the input it comes from by key. A renamed input would leave a
dimension without its value and an input without its letter, silently;
these checks fail instead."""
from __future__ import annotations

import re
from pathlib import Path

from eda_agent.engineering import toolkit
from eda_agent.web import toolkit_view

PAGE = (Path(toolkit_view.__file__).parent / "dashboard_static" / "workbench.html").read_text(
    encoding="utf-8")
BLOCK = PAGE[PAGE.index("/* ================================================================ calculators */"):
             PAGE.index('$("#boardbtn").addEventListener')]
KEYS = {name: {i.key for i in calc.inputs} for name, calc in toolkit.REGISTRY.items()}
ALL_KEYS = set().union(*KEYS.values())


def _object(name: str) -> str:
    m = re.search(r"const " + name + r" = \{(.*?)\};", BLOCK, re.S)
    assert m, name
    return m.group(1)


def test_every_drawing_names_a_calculator_and_its_inputs():
    table = BLOCK[BLOCK.index("function tkFigKeys(c)"):BLOCK.index("const TK_GRP_OF")]
    pairs = re.findall(r"(\w+): \[([^\]]*)\]", table)
    assert len(pairs) >= 10, "the drawing table was not found"
    for name, keys in pairs:
        assert name in KEYS, f"drawing for unknown calculator {name}"
        for key in re.findall(r'"(\w+)"', keys):
            assert key in KEYS[name], f"{name} has no input {key}"


def test_the_section_letters_are_inputs_of_the_impedance_calculators():
    section = re.search(r'\["w", "s", "h", "h1", "h2", "h_layer", "t", "g", "cover"\]', BLOCK)
    assert section
    imp = [n for n, c in toolkit.REGISTRY.items() if c.group in ("impedance", "pairs")]
    for key in ("w", "s", "h", "h1", "h2", "h_layer", "t", "g", "cover"):
        assert any(key in KEYS[n] for n in imp), key
    vchain = BLOCK[BLOCK.index("const vkeys = {"):BLOCK.index("let prev = yb;")]
    for name, keys in re.findall(r"(\w+): (?:gt != null \? )?\[([^\]]*)\]", vchain):
        assert name in KEYS, name
        for key in re.findall(r'"(\w+)"', keys):
            assert key in KEYS[name], f"{name} has no input {key}"


def test_every_grouped_input_exists():
    for key in re.findall(r"(\w+): \"(?:cfg|mat|coat|rough|board|solver)\"", _object("TK_GRP_OF")):
        assert key in ALL_KEYS, key
    for key in re.findall(r"(\w+): \"", _object("TK_SYM")):
        assert key in ALL_KEYS or key == "r", key


def test_the_drawings_use_what_the_solver_meshed():
    # Copper, laminate, planes and the solder mask coating all come from
    # the section the server sends.
    sec = BLOCK[BLOCK.index("function tkSection(sec, c)"):BLOCK.index("function tkSynth(c)")]
    for part in ("sec.metals", "sec.dielectrics", "sec.coatings", "sec.ground_bottom", "sec.ground_top"):
        assert part in sec, part
    assert "if (r.section) return tkSection(r.section, c);" in BLOCK


def test_the_calculators_tab_uses_the_whole_width():
    # The board navigator and the side panel mean nothing to a calculator.
    assert ('#app[data-mode="calc"] { grid-template-columns:0 1fr 0; } '
            '#app[data-mode="calc"] #side, #app[data-mode="calc"] #nav { display:none; }') in PAGE


def test_an_input_and_its_dimension_light_up_together():
    assert 'data-k="${esc(i.key)}"' in BLOCK
    assert '<g class="dm" data-k="${esc(key)}">' in BLOCK
    assert "#pane .tkrow[data-k=" in BLOCK and "#pane .dm[data-k=" in BLOCK
