# SPDX-License-Identifier: Apache-2.0
"""Skill metadata and structured rules: the repo's skills validate, RULES.md
is current, client rules override generic ones, private terms are caught."""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from eda_agent import skills_catalog as sc

REPO_SKILLS = Path(__file__).resolve().parents[1] / "skills"


def test_repo_skills_are_valid_and_rendered():
    skills, _ = sc.load_all(generic_root=REPO_SKILLS)
    assert len(skills) >= 3
    assert sc.validate(skills) == []
    assert sum(len(s.rules) for s in skills) > 10


def test_every_repo_skill_declares_a_known_category():
    skills, cats = sc.load_all(generic_root=REPO_SKILLS)
    for s in skills:
        assert cats.known(s.category), s.name


def _skill(root: Path, name: str, rules: str = "", category: str = "library",
           extra_meta: str = "") -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: test skill\nmetadata:\n"
        f"  category: {category}\n  backends: altium\n{extra_meta}---\n\nBody\n",
        encoding="utf-8")
    if rules:
        (d / "rules.yaml").write_text(textwrap.dedent(rules), encoding="utf-8")
    return d


@pytest.fixture
def roots(tmp_path):
    generic = tmp_path / "generic"
    generic.mkdir()
    (generic / "categories.yaml").write_text(
        (REPO_SKILLS / "categories.yaml").read_text(encoding="utf-8"),
        encoding="utf-8")
    ws = tmp_path / "ws"
    (ws / ".eda-agent" / "skills").mkdir(parents=True)
    return generic, ws


RULE = """\
schema: eda-agent/skill-rules/v1
rules:
  - id: footprint.example
    applies_to: footprint
    severity: {sev}
    rule: {text}
"""


def test_client_rule_replaces_generic_rule_with_same_id(roots):
    generic, ws = roots
    _skill(generic, "gen", RULE.format(sev="should", text="generic text"))
    _skill(ws / ".eda-agent" / "skills", "client-x",
               RULE.format(sev="must", text="client text"))
    skills, _ = sc.load_all(ws, generic_root=generic)
    sc.render_all(skills)
    skills, _ = sc.load_all(ws, generic_root=generic)
    assert sc.validate(skills) == []
    rules = sc.query_rules(skills, applies_to="footprint")
    assert [(r.rule, r.scope) for r in rules] == [("client text", "client")]
    generic_only, _ = sc.load_all(generic_root=generic)
    assert sc.query_rules(generic_only)[0].rule == "generic text"


def test_severity_filter_should_includes_must(roots):
    generic, _ = roots
    _skill(generic, "gen", """\
        schema: eda-agent/skill-rules/v1
        rules:
          - {id: a.one, severity: must, rule: x}
          - {id: a.two, severity: should, rule: y}
          - {id: a.three, severity: info, rule: z}
        """)
    skills, _ = sc.load_all(generic_root=generic)
    got = {r.id for r in sc.query_rules(skills, severity="should")}
    assert got == {"a.one", "a.two"}


def test_bad_rules_are_reported_not_raised(roots):
    generic, _ = roots
    _skill(generic, "gen", """\
        schema: eda-agent/skill-rules/v1
        rules:
          - {id: Bad_Id, severity: sometimes, rule: x, category: nope, colour: red}
          - {id: a.dup, severity: must, rule: x}
          - {id: a.dup, severity: must, rule: y, applies_to: toaster}
        """)
    skills, _ = sc.load_all(generic_root=generic)
    text = "\n".join(sc.validate(skills))
    for needle in ("id must be dotted", "severity must be", "unknown category",
                   "unknown keys", "twice", "unknown applies_to",
                   "RULES.md is missing"):
        assert needle in text, needle


def test_render_keeps_rules_md_when_rules_yaml_is_broken(roots):
    """A YAML syntax error must not wipe the last good RULES.md."""
    generic, _ = roots
    d = _skill(generic, "gen", RULE.format(sev="must", text="good text"))
    skills, _ = sc.load_all(generic_root=generic)
    sc.render_all(skills)
    good = (d / "RULES.md").read_text(encoding="utf-8")
    (d / "rules.yaml").write_text(
        RULE.format(sev="must", text="Check this: broken"), encoding="utf-8")
    skills, _ = sc.load_all(generic_root=generic)
    assert sc.render_all(skills) == []
    assert (d / "RULES.md").read_text(encoding="utf-8") == good
    assert any("not valid YAML" in p for p in sc.validate(skills))


def test_frontmatter_problems(roots):
    generic, _ = roots
    _skill(generic, "wrong", category="banana",
           extra_meta="  tags: [a, b]\n  scope: client\n")
    skills, _ = sc.load_all(generic_root=generic)
    text = "\n".join(sc.validate(skills))
    assert "unknown category 'banana'" in text
    assert "metadata.tags must be a string" in text
    assert "metadata.scope is 'client'" in text


def test_private_terms_never_reach_generic_skills(roots):
    generic, ws = roots
    _skill(generic, "gen", RULE.format(sev="must", text="as Acmecorp wants"))
    (ws / ".eda-agent" / "skills" / "private-terms.txt").write_text(
        "# client names\nacmecorp\n", encoding="utf-8")
    skills, _ = sc.load_all(ws, generic_root=generic)
    sc.render_all(skills)
    skills, _ = sc.load_all(ws, generic_root=generic)
    problems = sc.validate(skills, sc.private_terms(ws))
    assert any("private term" in p for p in problems)
    # the problem message never repeats the term itself
    assert not any("acmecorp" in p.lower() for p in problems)


def test_rendered_rules_name_the_backend(roots):
    generic, _ = roots
    _skill(generic, "gen", RULE.format(sev="must", text="use lib_check_pcblib"))
    skills, _ = sc.load_all(generic_root=generic)
    md = sc.render_rules_md(skills[0])
    assert "backend: Altium" in md and "**MUST** `footprint.example`" in md


def test_cli_check_and_rules(capsys):
    from eda_agent import cli

    assert cli.cmd_skills("check") == 0
    assert cli.cmd_skills("rules", applies_to="footprint", as_json=True) == 0
    out = capsys.readouterr().out
    assert "footprint.designator-string" in out


def test_params_carry_machine_values(roots):
    generic, _ = roots
    _skill(generic, "gen", """\
        schema: eda-agent/skill-rules/v1
        rules:
          - id: footprint.designator-layer
            severity: must
            rule: Designator on the top designator layer
            params: {layer: Mechanical 19, x_mm: 0, tol_mm: 0.001}
          - {id: a.bad, severity: must, rule: x, params: [1, 2]}
        """)
    skills, _ = sc.load_all(generic_root=generic)
    r = sc.query_rules(skills, text="designator")[0]
    assert r.params == {"layer": "Mechanical 19", "x_mm": 0, "tol_mm": 0.001}
    assert "Values: layer=Mechanical 19" in sc.render_rules_md(skills[0])
    assert any("params must be a mapping" in p for p in sc.validate(skills))
