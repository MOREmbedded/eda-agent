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
| [pcb-layout](pcb-layout/SKILL.md) | pcb | Placement and routing strategy: floorplan first, reference layout as seed, routing order, fan-out, return paths. |
| [schematic-style](schematic-style/SKILL.md) | schematic | Schematic drawing rules and porting a vendor reference design onto your own library (`altium365_match_bom`). |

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

## Rule gate (always on)

Rules are enforced by the server, not left to the agent's memory
(`src/eda_agent/rules_gate.py`):

1. **Loaded before editing.** The first call of any tool that changes a
   symbol, footprint, 3D model or managed item is refused, and the refusal
   lists the rules for that object kind (generic plus the workspace's own,
   with their `params`). The next call goes through. `lib_get_rules` loads
   them up front. The load expires after two hours, so a long session
   whose early context was compacted gets the rules again.
2. **Checked before handing over.** Every gated edit is recorded in
   `<workspace>\.eda\rules-gate.json` as unverified. `lib_check_rules`
   takes a verdict for every MUST rule (`pass`, `fail: why`,
   `n/a: why`); a missing rule or a failure leaves the item unverified.
   The Claude Code Stop hook (`eda-agent skills stop-check`, added by
   `link-skills.ps1` through `eda-agent skills install-hooks`) refuses to
   end the turn while anything is unverified.

The design workspace is `EDA_AGENT_DESIGN_WORKSPACE`, else
`EDA_AGENT_DOCS_ROOT`, else the nearest folder with `.eda-agent` or `.eda`
above the server's directory. There is no switch for people;
`EDA_AGENT_RULE_GATE=off` is set only by the test suite.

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
