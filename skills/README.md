# Skills

Agent skill files that ship with eda-agent. This folder is the single
source of the **generic** skills: the ones that hold whatever design
workspace you work in. They are linked into each workspace, never copied,
so a fix made here reaches every workspace at once.

| Skill | Category | What it covers |
|-------|----------|----------------|
| [autodesign](autodesign/SKILL.md) | workflow | Drives an autonomous spec-to-board PCB design run with the eda-agent MCP server. |
| [part-docs](part-docs/SKILL.md) | research | Fetches a part's official documents (datasheet, package drawing, app notes, STEP model) from the manufacturer's own site, unattended, with `part_fetch_docs` or `eda-agent part-fetch-docs`. |
| [altium-library-authoring](altium-library-authoring/SKILL.md) | library | Tool gotchas, recipes and checks for building Altium symbols, footprints, 3D models and A365 components. |

## Skill format

A skill is a folder with up to three files:

| File | Holds | Edited by |
|------|-------|-----------|
| `SKILL.md` | Markdown the agent reads: purpose, recipes, tool notes. YAML frontmatter with `name`, `description` and a `metadata` block. | Hand |
| `rules.yaml` | Atomic, checkable rules in a fixed schema. Optional. | Hand |
| `RULES.md` | The rules rendered for the agent. | `eda-agent skills render` |

Prose stays in Markdown, because recipes and gotchas read better as text.
A statement that is binding, short and checkable belongs in `rules.yaml`.

### Frontmatter

```yaml
---
name: altium-library-authoring          # equals the folder name
description: When to use this skill ... # what the agent matches on, max 1024 chars
metadata:                               # Agent Skills format: string values only
  category: library                     # one key from categories.yaml
  scope: generic                        # generic (this folder) or client
  applies_to: symbol, footprint, model3d
  backends: altium
  tags: a365, symbols, footprints
---
```

### Rules

```yaml
schema: eda-agent/skill-rules/v1
defaults:                 # merged into every rule
  backends: altium
rules:
  - id: footprint.designator-string     # stable, dotted, lowercase
    category: library                   # from categories.yaml
    applies_to: footprint               # from categories.yaml applies_to
    severity: must                      # must | should | info
    rule: The .Designator text is of type String, never Frame ...
    why: A Frame's Location is its lower-left corner ...   # optional
    check: {tool: lib_check_pcblib, automated: "yes"}      # optional
    params: {text_kind: string, x_mm: 0, y_mm: 0}   # optional: values a checker reads
    since: 2026-12-07                   # optional
    source: IPC-7351B                   # optional
    tags: designator                    # optional
```

`params` is a free mapping of the values a checker needs (layer, size,
tolerance, unit in the key name such as `x_mm`, `pin_length_mil`). A tool
that enforces a rule reads the same file, so the rule and its check never
drift apart: `eda_agent.skills_catalog.load_all(workspace)` plus
`query_rules(...)`, or `eda-agent skills rules --json`.

A client rule with the same `id` as a generic rule replaces it in that
workspace, so a house rule can tighten a generic one without forking it.

### Categories

[`categories.yaml`](categories.yaml) is the shared vocabulary: `schematic`,
`pcb`, `library`, `a365`, `components-search`, `components-replacement`,
`review`, `research`, `simulation`, `manufacturing`, `workflow`, plus the
`applies_to` objects (symbol, footprint, model3d, component, a365-item, ...).
A workspace may add entries in its own `.eda-agent/skills/categories.yaml`.

Keep skills few and broad. The agent picks a skill by its description, so
many small skills cost context and get picked wrongly; categories live in
the metadata and on each rule, not in the folder layout.

### Commands

```powershell
eda-agent skills list   --workspace D:\workspace_client\hw
eda-agent skills rules  --workspace D:\workspace_client\hw --category library --applies-to footprint --severity must
eda-agent skills render --workspace D:\workspace_client\hw   # after editing any rules.yaml
eda-agent skills check  --workspace D:\workspace_client\hw   # schema, vocabulary, RULES.md current, private terms
```

`check` also reads `<workspace>\.eda-agent\skills\private-terms.txt` (one
word per line: client and product names) and fails when a generic skill
contains any of them. The list stays in the workspace, never in this repository.

## Workspace layout

Every design workspace uses the same layout:

| Folder | Holds |
|--------|-------|
| `<eda-agent>\skills` | Generic skills (this folder). One source, linked. |
| `<workspace>\.eda-agent\skills` | The client's own skills: house rules, part conventions, review checklists. They stay with that client's workspace and are never shared with another. |
| `<workspace>\.eda` | Working data: datasheets, drafts, models, scratch files. |
| `<workspace>\.claude\skills` | Hidden. Only junctions to the two skill folders above. Claude Code looks for skills under this name; nothing real is kept here. |

Nothing goes into the user profile on the system drive (`~/.claude/skills`):
a copy there drifts from the source and leaks between clients.

## Linking a workspace

[`scripts/link-skills.ps1`](../scripts/link-skills.ps1) builds the layout
for one workspace. It links every generic skill and every client skill into
`<workspace>\.claude\skills` as a directory junction (no administrator
rights needed), hides `.claude`, and refuses to replace a real folder, so a
stale copy is never lost silently.

```powershell
D:\workspace\eda-agent\scripts\link-skills.ps1 -Workspace D:\workspace_client\hw
```

Run it again after adding a skill, here or in the workspace. A client skill
whose name matches a generic one wins in that workspace.

## Other clients

The autodesign protocol is also available without any skill file: call the
`design_autonomy_guide` tool, or invoke the `autonomous_design` MCP prompt.
Both need the design harness, which the Altium and EasyEDA backends register
and the KiCad backend does not. See
[../docs/AUTONOMOUS_DESIGN.md](../docs/AUTONOMOUS_DESIGN.md).
