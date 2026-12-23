#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Turn README.md into the README of a mirror that renders plain Markdown.

Usage:
    python scripts/mirror_readme.py --clone-url URL                # rewrite README.md in place
    python scripts/mirror_readme.py --clone-url URL --out FILE     # write it elsewhere

Bitbucket shows no HTML, no SVG and no picture sizes, and a mirror's front
page should not send its readers to another host. So the HTML header, the
badges, the video and the "About" section go, ``<img>`` becomes a Markdown
picture, small pictures stand side by side in a table, and the clone
command names the mirror. The text is otherwise the README's own, so it
never has to be kept in step by hand.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Pictures that stand side by side, with the heading of each column.
ROWS = (
    (("dashboard.png", "Log"), ("status_perf.png", "Perf"), ("dashboard_config.png", "Config")),
    (("web_features.png", "Features"), ("web_simulation.png", "Simulation")),
)

LINKS = (
    ("Getting started", "docs/GETTING_STARTED.md"), ("Features", "docs/FEATURES.md"),
    ("Tool reference", "docs/TOOL_REFERENCE.md"), ("Changelog", "CHANGELOG.md"),
    ("License: Apache-2.0", "LICENSE"),
)


def _header(text: str) -> str:
    """The title, the bold tagline and the paragraph under it, then the links."""
    title = re.search(r"^# .+$", text, re.M)
    pitch = re.search(r"^\*\*.+?\*\*\n\n(?:.+\n)+", text[title.end():], re.M)
    links = " \u00b7 ".join(f"[{name}]({target})" for name, target in LINKS)
    return f"{title[0]}\n\n{pitch[0]}\n{links}\n\n"


def _side_by_side(text: str, columns: tuple[tuple[str, str], ...]) -> str:
    found = [re.search(rf"!\[[^\]]*\]\(assets/{re.escape(name)}\)\n+", text) for name, _ in columns]
    if not all(found):
        missing = [name for (name, _), hit in zip(columns, found) if not hit]
        raise ValueError(f"README.md no longer shows {', '.join(missing)}; update ROWS")
    table = ("| " + " | ".join(head for _, head in columns) + " |\n|" + "---|" * len(columns)
             + "\n| " + " | ".join(hit[0].strip() for hit in found) + " |\n\n")
    start = min(hit.start() for hit in found)
    for hit in sorted(found, key=lambda h: h.start(), reverse=True):
        text = text[:hit.start()] + text[hit.end():]
    return text[:start] + table + text[start:]


def convert(text: str, clone_url: str) -> str:
    text = text.replace("\r\n", "\n")
    text = _header(text) + text[text.index("> [!WARNING]"):]
    text = text.replace("> [!WARNING]\n", "")
    text = re.sub(r"</?(?:p|div)[^>]*>\n?", "", text)
    text = re.sub(r'<img src="([^"]+)" alt="([^"]*)"[^>]*>',
                  lambda m: f"![{m[2]}]({re.sub(r'[.]svg$', '.png', m[1])})\n", text)
    for columns in ROWS:
        text = _side_by_side(text, columns)
    text = re.sub(r"(git clone )\S+", lambda m: m[1] + clone_url, text)
    text = re.sub(r"^The same pages, with search, are on the \[website\].*\n\n", "", text, flags=re.M)
    text = text[:text.index("\n## About\n")].rstrip() + "\n"
    return re.sub(r"\n{3,}", "\n\n", text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--clone-url", required=True, help="the mirror's own address")
    parser.add_argument("--source", type=Path, default=ROOT / "README.md")
    parser.add_argument("--out", type=Path, default=ROOT / "README.md")
    args = parser.parse_args()
    text = convert(args.source.read_text(encoding="utf-8"), args.clone_url)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
