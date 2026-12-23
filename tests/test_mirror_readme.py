# SPDX-License-Identifier: Apache-2.0
"""The mirror's README: plain Markdown, the README's own text, no other host."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = "https://example.org/team/eda-agent.git"


def _convert() -> str:
    spec = importlib.util.spec_from_file_location("mirror_readme", ROOT / "scripts" / "mirror_readme.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.convert((ROOT / "README.md").read_text(encoding="utf-8"), URL)


def test_it_is_plain_markdown():
    text = _convert()
    assert text.startswith("# eda-agent\n\n**")
    assert not re.search(r"</?(?:p|div|img|br|details|summary)\b", text), "Bitbucket shows HTML as text"
    assert "[!WARNING]" not in text and ".svg" not in text
    assert "\n\n\n" not in text


def test_every_link_stays_on_the_mirror():
    text = _convert()
    outside = [u for u in re.findall(r"https?://[^\s)]+", text) if u != URL]
    assert not outside, f"the mirror's README links elsewhere: {outside}"
    assert f"git clone {URL}\n" in text
    targets = {t for t in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", text)}
    missing = [t for t in sorted(targets) if not (ROOT / t).exists()]
    assert not missing, f"the mirror's README names files that are not there: {missing}"


def test_the_sections_are_the_readmes_own():
    source = (ROOT / "README.md").read_text(encoding="utf-8")
    heads = [h for h in re.findall(r"^## .+$", source, re.M) if h != "## About"]
    assert re.findall(r"^## .+$", _convert(), re.M) == heads
