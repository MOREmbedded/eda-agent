# Skills and the rule gate

eda-agent ships agent skills: Markdown files that Claude Code (or another
client that reads the Agent Skills format) loads when a task matches. Each
skill can also carry a `rules.yaml` of short rules such as "the footprint
`.Designator` is a String at 0,0". The server reads those rules and blocks
library edits that would skip them.

Example: the first `lib_add_footprint_text` call in a session returns
`RULES_NOT_LOADED` with every footprint rule of the workspace;
the second call runs. When the agent tries to end its turn with that
footprint unchecked, the Stop hook sends it back to answer every MUST rule
with `lib_check_rules`.

## What a skill is

A skill is a folder under [`skills/`](../skills/README.md):

| File | Holds |
|------|-------|
| `SKILL.md` | Markdown the agent reads: purpose, recipes, tool notes. YAML frontmatter with `name`, `description` and a `metadata` block (category, scope, applies_to, backends, tags). |
| `rules.yaml` | Short, binding, checkable rules in a fixed schema (`eda-agent/skill-rules/v1`). |
| `RULES.md` | The rules rendered for the agent by `eda-agent skills render`. |

Each rule has a stable `id`, a `category`, the objects it `applies_to`, a
`severity` (`must`, `should`, `info`), the rule text, and optionally `why`,
`check`, `source`, `since` and `params`. `params` holds the values a checker
reads (layer names, sizes, tolerances), so a verification tool and the rule
it enforces never drift apart.

The vocabulary lives in [`skills/categories.yaml`](../skills/categories.yaml):
`schematic`, `pcb`, `library`, `a365`, `components-search`,
`components-replacement`, `review`, `research`, `simulation`,
`manufacturing` and `workflow`, plus the objects rules apply to (symbol,
footprint, model3d, component, a365-item, ...).

## Generic and workspace rules

| Where | Holds |
|-------|-------|
| `<eda-agent>/skills` | Generic skills and rules, one source, linked into every workspace. |
| `<workspace>/.eda-agent/skills` | A workspace's own skills and house rules. They never enter this repository. |

A workspace rule with the same `id` as a generic rule replaces it in that
workspace, so a house rule can tighten a generic one (for example, fix the
designator layer) without forking it. `private-terms.txt` in the workspace
lists names that must never appear in the generic skills; `skills check`
enforces it.

## The rule gate

The gate sits in the server's tool dispatch, so it applies to every MCP client:

1. **Rules before the first edit.** The first call of a tool that changes a
   symbol, footprint, 3D model or Altium 365 item is refused, and the
   refusal lists the rules for that kind of object, with their values.
   Nothing is changed; the next call goes through. `lib_get_rules` loads
   them up front. The load lasts two hours, so a long session gets the
   rules again after its early context is gone.
2. **A plan before a new item.** A call that would make a new symbol,
   footprint or Altium 365 item is refused until the library was asked about
   it in the last two hours: `lib_plan_part`, `lib_plan_batch` or
   `altium365_match_bom`. That is how a duplicate is found before it is
   drawn, not after.
3. **A rule-by-rule check before hand-over.** Every gated edit is recorded
   as unverified in `<workspace>/.eda/rules-gate.json`. `lib_check_rules`
   takes a verdict for every MUST rule (`pass`, `fail: why`, `n/a: why`);
   a missing rule or a failure leaves the item unverified.
4. **A Stop hook.** `eda-agent skills stop-check`, installed into each
   workspace's Claude Code settings by `scripts/link-skills.ps1`, keeps the
   session from finishing while an edited item is unverified.

The design workspace is taken from `EDA_AGENT_DESIGN_WORKSPACE`, else
`EDA_AGENT_DOCS_ROOT`, else the nearest folder with `.eda-agent` or `.eda`
above the server's directory. The gate has no user switch.

## Commands

| Command | Does |
|---------|------|
| `eda-agent skills list --workspace WS` | Skills with category, scope and rule count |
| `eda-agent skills rules --workspace WS --category library --applies-to footprint --severity must [--json]` | The merged rules, generic plus the workspace's own |
| `eda-agent skills check --workspace WS` | Schema, vocabulary, RULES.md up to date, no private terms in generic skills |
| `eda-agent skills render --workspace WS` | Regenerates RULES.md after a `rules.yaml` edit |
| `eda-agent skills install-hooks --workspace WS` | Adds the Stop hook to `WS/.claude/settings.json` |
| `eda-agent skills gate-status --workspace WS` | What is edited and not yet verified |

MCP tools: `lib_get_rules` (load and read the rules) and `lib_check_rules`
(record the check of one item).

See [skills/README.md](../skills/README.md) for the file formats and the
workspace layout.
