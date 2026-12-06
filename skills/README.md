# Skills

Agent skill files that ship with eda-agent. This folder is the single
source of the **generic** skills: the ones that hold whatever design
workspace you work in. They are linked into each workspace, never copied,
so a fix made here reaches every workspace at once.

| Skill | What it covers |
|-------|----------------|
| [autodesign](autodesign/SKILL.md) | Drives an autonomous spec-to-board PCB design run with the eda-agent MCP server. |
| [part-docs](part-docs/SKILL.md) | Fetches a part's official documents (datasheet, package drawing, app notes, STEP model) from the manufacturer's own site, unattended, with `part_fetch_docs` or `eda-agent part-fetch-docs`. |
| [altium-library-authoring](altium-library-authoring/SKILL.md) | Tool gotchas, recipes and checks for building Altium symbols, footprints, 3D models and A365 components. |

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
