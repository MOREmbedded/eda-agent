# SPDX-License-Identifier: Apache-2.0
r"""Skill catalogue: categories, metadata and structured rules.

A skill is a folder with a ``SKILL.md`` (Markdown the agent reads, with
YAML frontmatter) and, optionally, a ``rules.yaml`` (atomic, checkable
rules in a fixed schema). This module reads both, validates them against
the shared vocabulary in ``skills/categories.yaml``, renders the rules to
``RULES.md`` for the agent, and answers queries such as "every MUST rule
for footprints, generic plus this workspace's own".

Two kinds of skill folder are read:

* generic: this checkout's ``skills`` folder (or ``EDA_AGENT_SKILLS_DIR``);
* client: ``<workspace>\.eda-agent\skills``. A client rule with the same
  id as a generic rule replaces it in that workspace.

SKILL.md frontmatter follows the Agent Skills format: ``name`` and
``description`` at the top level, everything else under ``metadata``,
whose values are strings (lists are comma-separated), so any client that
reads the standard keeps loading the file unchanged.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

RULES_SCHEMA = "eda-agent/skill-rules/v1"
CATEGORIES_SCHEMA = "eda-agent/skill-categories/v1"
SEVERITIES = ("must", "should", "info")
SCOPES = ("generic", "client")

_ID = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)+$")
_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_RULE_KEYS = {"id", "category", "applies_to", "severity", "rule", "why",
              "check", "since", "source", "tags", "backends", "params"}
_GENERATED = ("<!-- Generated from rules.yaml by `eda-agent skills render`. "
              "Edit rules.yaml, not this file. -->")


def _yaml():
    import yaml  # PyYAML, declared in pyproject

    return yaml


def generic_skills_dir() -> Path:
    """The generic skills folder: EDA_AGENT_SKILLS_DIR, else the checkout's."""
    env = os.environ.get("EDA_AGENT_SKILLS_DIR", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "skills"


def client_skills_dir(workspace: str | os.PathLike) -> Path:
    return Path(workspace) / ".eda-agent" / "skills"


def _split(value: Any) -> list[str]:
    """A metadata value as a list: comma-separated string or a YAML list."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).split(",") if p.strip()]


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

@dataclass
class Categories:
    categories: dict[str, dict]
    applies_to: dict[str, str]

    def known(self, category: str) -> bool:
        return category in self.categories


@dataclass
class Rule:
    id: str
    category: str
    severity: str
    rule: str
    applies_to: list[str] = field(default_factory=list)
    why: str = ""
    check: dict = field(default_factory=dict)
    since: str = ""
    source: str = ""
    tags: list[str] = field(default_factory=list)
    backends: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    skill: str = ""
    scope: str = "generic"

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in (
            "id", "category", "severity", "applies_to", "rule", "why",
            "check", "params", "since", "source", "tags", "backends", "skill",
            "scope")}
        return {k: v for k, v in d.items() if v not in ("", [], {})}


@dataclass
class Skill:
    name: str
    path: Path
    scope: str
    description: str = ""
    category: str = ""
    tags: list[str] = field(default_factory=list)
    applies_to: list[str] = field(default_factory=list)
    backends: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def to_dict(self, with_rules: bool = False) -> dict:
        d = {"name": self.name, "scope": self.scope, "category": self.category,
             "tags": self.tags, "applies_to": self.applies_to,
             "backends": self.backends, "description": self.description,
             "path": str(self.path), "rule_count": len(self.rules)}
        if with_rules:
            d["rules"] = [r.to_dict() for r in self.rules]
        return d


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def load_categories(root: Optional[Path] = None) -> Categories:
    path = (root or generic_skills_dir()) / "categories.yaml"
    data = _yaml().safe_load(path.read_text(encoding="utf-8")) or {}
    if data.get("schema") != CATEGORIES_SCHEMA:
        raise ValueError(f"{path}: schema must be {CATEGORIES_SCHEMA}")
    return Categories(categories=dict(data.get("categories") or {}),
                      applies_to=dict(data.get("applies_to") or {}))


def read_frontmatter(text: str) -> tuple[dict, str]:
    """Split a SKILL.md into (frontmatter dict, body)."""
    if not text.startswith("---"):
        return {}, text
    parts = text.split("\n---", 1)
    if len(parts) < 2:
        return {}, text
    head = parts[0][3:]
    body = parts[1].split("\n", 1)[1] if "\n" in parts[1] else ""
    data = _yaml().safe_load(head) or {}
    return (data if isinstance(data, dict) else {}), body


def _load_rules(path: Path, skill: Skill, cats: Categories) -> None:
    try:
        data = _yaml().safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # YAML syntax: report, do not raise
        skill.problems.append(f"{path.name}: not valid YAML ({exc})")
        return
    if data.get("schema") != RULES_SCHEMA:
        skill.problems.append(f"{path.name}: schema must be {RULES_SCHEMA}")
    defaults = data.get("defaults") or {}
    for i, raw in enumerate(data.get("rules") or []):
        where = f"{path.name} rule #{i + 1}"
        if not isinstance(raw, dict):
            skill.problems.append(f"{where}: not a mapping")
            continue
        merged = {**defaults, **raw}
        extra = set(merged) - _RULE_KEYS
        if extra:
            skill.problems.append(f"{where}: unknown keys {sorted(extra)}")
        rid = str(merged.get("id", "")).strip()
        where = f"{path.name} {rid or where}"
        if not _ID.match(rid):
            skill.problems.append(f"{where}: id must be dotted lowercase, "
                                  f"e.g. footprint.designator-at-origin")
        since = merged.get("since", "")
        if isinstance(since, (_dt.date, _dt.datetime)):
            since = since.isoformat()[:10]
        rule = Rule(
            id=rid,
            category=str(merged.get("category") or skill.category).strip(),
            severity=str(merged.get("severity", "")).strip().lower(),
            rule=" ".join(str(merged.get("rule", "")).split()),
            applies_to=_split(merged.get("applies_to")),
            why=" ".join(str(merged.get("why", "") or "").split()),
            check=dict(merged.get("check") or {}),
            since=str(since or ""),
            source=str(merged.get("source", "") or ""),
            tags=_split(merged.get("tags")),
            backends=_split(merged.get("backends")) or list(skill.backends),
            params=merged.get("params") or {},
            skill=skill.name, scope=skill.scope)
        if not isinstance(rule.params, dict):
            skill.problems.append(f"{where}: params must be a mapping")
            rule.params = {}
        if not rule.rule:
            skill.problems.append(f"{where}: empty rule text")
        if rule.severity not in SEVERITIES:
            skill.problems.append(f"{where}: severity must be one of {SEVERITIES}")
        if not cats.known(rule.category):
            skill.problems.append(f"{where}: unknown category {rule.category!r}")
        for a in rule.applies_to:
            if a not in cats.applies_to:
                skill.problems.append(f"{where}: unknown applies_to {a!r}")
        if rule.since and not re.match(r"^\d{4}-\d{2}-\d{2}$", rule.since):
            skill.problems.append(f"{where}: since must be YYYY-MM-DD")
        skill.rules.append(rule)


def load_skill(folder: Path, scope: str, cats: Categories) -> Skill:
    md = folder / "SKILL.md"
    skill = Skill(name=folder.name, path=folder, scope=scope)
    try:
        meta, _ = read_frontmatter(md.read_text(encoding="utf-8"))
    except Exception as exc:
        skill.problems.append(f"SKILL.md: frontmatter is not valid YAML ({exc})")
        meta = {}
    name = str(meta.get("name", "")).strip()
    if name != folder.name:
        skill.problems.append(f"SKILL.md: name {name!r} must equal the folder "
                              f"name {folder.name!r}")
    if not _NAME.match(folder.name):
        skill.problems.append("folder name must be lowercase-with-hyphens")
    skill.description = " ".join(str(meta.get("description", "")).split())
    if not skill.description:
        skill.problems.append("SKILL.md: description is empty")
    elif len(skill.description) > 1024:
        skill.problems.append("SKILL.md: description over 1024 characters")
    m = meta.get("metadata") or {}
    if not isinstance(m, dict):
        skill.problems.append("SKILL.md: metadata must be a mapping")
        m = {}
    for k, v in m.items():
        if not isinstance(v, str):
            skill.problems.append(f"SKILL.md: metadata.{k} must be a string "
                                  f"(comma-separated for lists)")
    skill.category = str(m.get("category", "")).strip()
    skill.tags = _split(m.get("tags"))
    skill.applies_to = _split(m.get("applies_to"))
    skill.backends = _split(m.get("backends"))
    declared = str(m.get("scope", "")).strip()
    if declared and declared != scope:
        skill.problems.append(f"SKILL.md: metadata.scope is {declared!r} but "
                              f"the skill sits in the {scope} folder")
    if not skill.category:
        skill.problems.append("SKILL.md: metadata.category is missing")
    elif not cats.known(skill.category):
        skill.problems.append(f"SKILL.md: unknown category {skill.category!r}")
    for a in skill.applies_to:
        if a not in cats.applies_to:
            skill.problems.append(f"SKILL.md: unknown applies_to {a!r}")
    rules = folder / "rules.yaml"
    if rules.exists():
        _load_rules(rules, skill, cats)
        rendered = folder / "RULES.md"
        if not rendered.exists() or rendered.read_text(encoding="utf-8") \
                != render_rules_md(skill):
            skill.problems.append("RULES.md is missing or out of date: run "
                                  "`eda-agent skills render`")
    return skill


def _skill_folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir()
                  if p.is_dir() and (p / "SKILL.md").exists())


def load_all(workspace: str | os.PathLike | None = None,
             generic_root: Optional[Path] = None) -> tuple[list[Skill], Categories]:
    """Generic skills, then the workspace's client skills (if a workspace)."""
    root = generic_root or generic_skills_dir()
    cats = load_categories(root)
    skills = [load_skill(p, "generic", cats) for p in _skill_folders(root)]
    if workspace:
        cdir = client_skills_dir(workspace)
        extra = cdir / "categories.yaml"
        if extra.exists():  # a client may add categories, never remove
            more = load_categories(cdir)
            cats.categories.update(more.categories)
            cats.applies_to.update(more.applies_to)
        skills += [load_skill(p, "client", cats) for p in _skill_folders(cdir)]
    return skills, cats


# --------------------------------------------------------------------------
# Validation, query, rendering
# --------------------------------------------------------------------------

def private_terms(workspace: str | os.PathLike | None) -> list[str]:
    """Words that must never appear in generic skills (client names etc.).

    Kept in the client workspace, ``.eda-agent/skills/private-terms.txt``,
    one per line, so the list itself never enters this repository.
    """
    if not workspace:
        return []
    path = client_skills_dir(workspace) / "private-terms.txt"
    if not path.exists():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def validate(skills: Iterable[Skill],
             terms: Iterable[str] = ()) -> list[str]:
    """Every problem, as 'scope/skill: message'. Empty means valid."""
    out: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    terms = [t for t in terms if t]
    for s in skills:
        out += [f"{s.scope}/{s.name}: {p}" for p in s.problems]
        for r in s.rules:
            key = (s.scope, r.id)
            if key in seen and seen[key] != s.name:
                out.append(f"{s.scope}/{s.name}: rule id {r.id} also in "
                           f"{seen[key]}")
            elif key in seen:
                out.append(f"{s.scope}/{s.name}: rule id {r.id} twice")
            seen[key] = s.name
        if s.scope == "generic" and terms:
            for f in sorted(s.path.rglob("*")):
                if not f.is_file() or f.suffix.lower() not in (
                        ".md", ".yaml", ".yml", ".txt", ".json"):
                    continue
                text = f.read_text(encoding="utf-8", errors="replace").lower()
                for t in terms:
                    if t.lower() in text:
                        out.append(f"generic/{s.name}: {f.name} names a "
                                   f"private term (see private-terms.txt)")
                        break
    return out


def effective_rules(skills: Iterable[Skill]) -> list[Rule]:
    """All rules; a client rule replaces a generic rule with the same id."""
    by_id: dict[str, Rule] = {}
    for s in sorted(skills, key=lambda s: s.scope != "generic"):
        for r in s.rules:
            by_id[r.id] = r
    return list(by_id.values())


def query_rules(skills: Iterable[Skill], *, category: str = "",
                applies_to: str = "", severity: str = "", tag: str = "",
                backend: str = "", text: str = "") -> list[Rule]:
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    out = []
    for r in effective_rules(skills):
        if category and r.category != category:
            continue
        if applies_to and r.applies_to and applies_to not in r.applies_to \
                and "any" not in r.applies_to:
            continue
        if severity and rank.get(r.severity, 9) > rank.get(severity, 9):
            continue  # "should" also returns "must"
        if tag and tag not in r.tags:
            continue
        if backend and r.backends and backend not in r.backends:
            continue
        if text and text.lower() not in (r.rule + " " + r.why + " " + r.id).lower():
            continue
        out.append(r)
    return sorted(out, key=lambda r: (r.category, rank.get(r.severity, 9), r.id))


def render_rules_md(skill: Skill) -> str:
    """RULES.md for one skill: grouped by category, MUST first."""
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    lines = [_GENERATED, "", f"# Rules: {skill.name}", "",
             "Each rule has a stable id. Query them with "
             "`eda-agent skills rules --category <c> --applies-to <a>`.", ""]
    cats: dict[str, list[Rule]] = {}
    for r in skill.rules:
        cats.setdefault(r.category, []).append(r)
    for cat in sorted(cats):
        lines += [f"## {cat}", ""]
        for r in sorted(cats[cat], key=lambda r: (rank.get(r.severity, 9), r.id)):
            scope = []
            if r.applies_to:
                scope.append(", ".join(r.applies_to))
            if r.backends:
                scope.append("backend: " + ", ".join(b.capitalize() if b != "easyeda"
                                                      else "EasyEDA" for b in r.backends))
            head = f"**{r.severity.upper()}** `{r.id}`"
            if scope:
                head += f" ({'; '.join(scope)})"
            lines.append(f"- {head}: {r.rule}")
            if r.why:
                lines.append(f"  Why: {r.why}")
            if r.check:
                chk = ", ".join(f"{k}: {v}" for k, v in r.check.items())
                lines.append(f"  Check: {chk}")
            if r.params:
                prm = ", ".join(f"{k}={v}" for k, v in r.params.items())
                lines.append(f"  Values: {prm}")
            if r.source:
                lines.append(f"  Source: {r.source}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_all(skills: Iterable[Skill]) -> list[Path]:
    """Write RULES.md beside every rules.yaml that changed; return them."""
    written = []
    for s in skills:
        if not (s.path / "rules.yaml").exists():
            continue
        if any("rules.yaml: not valid YAML" in p for p in s.problems):
            continue  # keep the last good RULES.md; `check` reports the error
        target = s.path / "RULES.md"
        text = render_rules_md(s)
        if not target.exists() or target.read_text(encoding="utf-8") != text:
            target.write_text(text, encoding="utf-8", newline="\n")
            written.append(target)
    return written
