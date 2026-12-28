<div align="center">

<img src="assets/logo.svg" alt="" width="72">

# eda-agent

**Let an AI work inside your live Altium Designer session.**

An MCP server that gives Claude, or any MCP client, around 850 tools on the design you have open:
schematic, PCB, libraries, review, fab output, signal and power integrity, and thermal analysis.
You watch every change happen in Altium.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Docs](https://img.shields.io/badge/docs-website-0A7E8C.svg)](https://morembedded.github.io/eda-agent/)
[![Tests](https://github.com/MOREmbedded/eda-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/MOREmbedded/eda-agent/actions/workflows/tests.yml)

[**Website**](https://morembedded.github.io/eda-agent/) ·
[Quick start](#quick-start) ·
[What it can do](#what-it-can-do) ·
[Documentation](#documentation) ·
[Changelog](CHANGELOG.md)

[![eda-agent demo: a round RGB LED board from spec to Gerbers in Altium Designer](assets/demo_round_led.jpg)](https://youtu.be/JnQsJlrpzBM)

*From a written spec to Gerbers: a 4-layer round LED board designed live in Altium. [Watch the video](https://youtu.be/JnQsJlrpzBM), or see [a power supply drawn from one sentence](https://youtu.be/ZwF9c97ZS6Y).*

</div>

> [!WARNING]
> **Experimental.** Not every tool is tested on every Altium version, and some can crash Altium's script engine.
> Back up your project first and read [Known limitations](docs/LIMITATIONS.md).

## Why eda-agent

- **Live, not batch.** Altium stays open and in charge. The AI reads the design you have open, answers questions about it and edits it in place.
- **Datasheet first.** The tools send the AI to the vendor datasheet and tell it never to make values up.
- **Fast.** Nearly every tool takes a list: 20 edits are one call and one undo step.
- **Your house rules.** Profiles and skills hold your naming, grids, design rules and library style, and a rule gate checks library work against them.
- **Physics on the real copper.** Signal integrity, supply drop, impedance and temperature are solved on the board you have open, and other simulators can check the answer.
- **You stay in control.** A window inside Altium shows every command and holds the switches for what the AI may change.

<p align="center">
<img src="assets/how_it_works.svg" alt="Your AI talks MCP to eda-agent on your PC, which drives your open Altium Designer through a script loop; simulators run as separate, optional programs" width="820">
</p>

## Quick start

You need **Windows**, **Python 3.11+** and **Altium Designer** (AD20 or newer is best). On a Mac, see [On a Mac (KiCad)](#on-a-mac-kicad).

**1. Install**

```bash
git clone https://github.com/MOREmbedded/eda-agent
cd eda-agent
python -m pip install -e .
eda-agent install-deps --all     # optional: every extra feature in one go
```

**2. Connect your AI**

```bash
claude mcp add -s user altium eda-agent
```

Any other MCP client: add a local **stdio** server that runs `eda-agent`. If `eda-agent` is not on your `PATH`, use `python -m eda_agent`:
`claude mcp add -s user altium -- python -m eda_agent`.

**3. Load the scripts into Altium**

```bash
eda-agent install-scripts
```

In Altium, open **Preferences -> Scripting System -> Global Projects -> Install from file** and pick `Altium_API.PrjScr` (once).
Start the link with **File -> Run Script -> Altium_API -> Dispatcher.pas -> StartMCPServer**, or with `eda-agent relaunch` from a terminal.

**4. Check it**

```bash
eda-agent doctor
```

Every line should pass. Now ask for something:

> *"List every part on the 3V3 rail and flag any whose datasheet limit is below 3.3 V."*
>
> *"Find all net labels that appear only once in the project. Those are probably typos."*
>
> *"Set every 0402 10k resistor to 1% and 50 V."*

Updates, workspaces and profiles are in [Getting started](docs/GETTING_STARTED.md).

### On a Mac (KiCad)

Altium is Windows only, so on macOS eda-agent drives **KiCad 9+** (`brew install --cask kicad`). In KiCad turn on **Preferences -> Plugins -> Enable KiCad API** and open your board, then run `python3 -m venv .venv && .venv/bin/python -m pip install -e .` and connect with the full path: `claude mcp add -s user kicad -e EDA_AGENT_BACKEND=kicad -- "$PWD/.venv/bin/eda-agent"`. `kicad_ping` checks the link. Claude Desktop, where KiCad is looked for, what stays Windows only and troubleshooting: [macOS (KiCad)](docs/MACOS.md).

## What it can do

### Review and edit

| Area | What you get | Guide |
|---|---|---|
| **Design review** | One call gives a snapshot of the design. A 31-check lint sweep, ERC, DRC and schematic-to-PCB net checks come with it. | [Features](docs/FEATURES.md) |
| **Schematic and PCB edits** | Place, wire, route, move and set parameters in bulk, with one undo. Compare two boards or two sheets, and import a DXF. | [Tool reference](docs/TOOL_REFERENCE.md) |
| **Place and route** | An auto-placer and router that show their proposal before anything is written, with an optional compiled core. | [Router engines](docs/ROUTER_ENGINES.md) |
| **Guided design runs** | Spec to board, reference redraw or dev-kit derivative, with optional EVT, DVT and PVT gates. | [Design modes](docs/DESIGN_MODES.md) |
| **Fab output** | Reads the Gerbers back and checks them against the board. Bundled JLCPCB and PCBWay stackups, and a cited rules database for 13 fabs. | [Fab and calculators](docs/FAB_AND_CALCULATORS.md) |
| **Calculators** | A PCB toolkit of 44 calculators: impedance and pairs from a 2D field solver, trace and via current, planes, crosstalk, passives. | [PCB toolkit](docs/PCB_TOOLKIT.md) |

### Build library parts

A new part takes a few large steps instead of hundreds of clicks:

| Step | Tool | What it does |
|---|---|---|
| Open | `lib_open_library` | Opens the library and sets units, grids and hidden pins from your profile, in one call |
| Plan | `lib_plan_part`, `lib_plan_batch` | Finds the symbol and footprint to reuse, and writes the name and description the way your library does |
| Pins | `part_get_pinout` | Takes the pin list from ST, AMD/Xilinx, BSDL, CubeMX or CSV data instead of a datasheet table |
| Finish | `lib_finish_symbol`, `lib_finish_footprint` | Fills pin descriptions, and copies pin-1 marks and text styles from a reviewed part |
| Check | `lib_verify_item` | Holds the item against every house rule in one call |
| Upload | `altium365_create_draft_from_file` | Puts it in an Altium 365 `__Draft` folder with its name and description. It never releases anything |
| Reuse | `altium365_where_used` | Names every project and release that uses an item, before you change it |

See [Using the tools](docs/USING_THE_TOOLS.md), [Skills and the rule gate](docs/SKILLS.md) and [Part sourcing](docs/PART_SOURCING.md).

### Simulate the real board

Every simulator runs behind one job model, so two engines can solve the same problem and be compared.

| Question | Built in | Other engines | Guide |
|---|---|---|---|
| What does each rail carry in every mode? | `design_calc_power_tree` | LTpowerPlanner files | [Power tree](docs/POWER_TREE.md) |
| Does the supply hold at every load? | `sim_pdn_ir_drop`, `sim_pdn_impedance` | FYPA | [PDN](docs/PDN.md) |
| How hot does the board get? | `sim_thermal_analysis` | FYTA | [Thermal](docs/THERMAL.md) |
| Which width and gap give my impedance? | `si_line_model`, `si_stackup_plan` | scikit-rf | [Transmission lines](docs/SI_LINES.md) |
| Does this net, pair or whole board pass? | `si_net_channel`, `si_board_check` | | [Nets](docs/SI_NETS.md), [board](docs/SI_BOARD.md) |
| Is the eye open at this data rate? | `si_channel_eye` | ngspice, LTspice | [Eyes and SPICE](docs/SI_TIME.md) |
| Will it radiate? | `sim_emc_prescan` | | [EMI/EMC and RF](docs/EMC_RF.md) |
| What are the S-parameters, or the antenna pattern? | | openEMS, Hertzon (3D FEM, planar) | [EMC and RF](docs/EMC_RF.md), [Hertzon](docs/HERTZON.md) |
| Does the circuit work? | SPICE model library and pin maps | Altium's simulator, LTspice | [SPICE models](docs/SPICE_MODELS.md) |

### Work with other tools

| With | What you get | Guide |
|---|---|---|
| **Altium 365** | Workspaces, the managed library and releases, through Nexar or directly, plus an offline copy to search. | [Engineering tools](docs/ENGINEERING_TOOLS.md) |
| **Altium's MCP server** | Uses Altium's own extension (AD 26.5+) where it is installed, with eda-agent's tools as the fallback. | [Altium's MCP server](docs/ALTIUM_MCP.md) |
| **altium_monkey** | BOM, netlist, drawings, Gerber or IPC-2581 from a saved project, with Altium closed. | [Exports without Altium](docs/ALTIUM_MONKEY.md) |
| **KiCad 10, EasyEDA Pro** | The same tool surface on other editors: 1,000+ with both backends (Altium and KiCad) registered. | [Backends](docs/BACKENDS.md) |
| **Optional features** | `eda-agent features`, or the dashboard's Features page, shows each one with its license and installs what you tick. | [Features and dependencies](docs/FEATURES_AND_DEPENDENCIES.md) |

## See it at work

**The status window** lives inside Altium. It shows every command with its time, totals per command, and the switches for
edits, deletes, saving, and menus and dialogs.

<p align="center">
<img src="assets/dashboard.png" alt="eda-agent status window in Altium, Log tab with the commands of a board review" width="260">
<img src="assets/status_perf.png" alt="eda-agent status window, Perf tab with totals per command" width="260">
<img src="assets/dashboard_config.png" alt="eda-agent status window, Config tab with the AI permission switches" width="260">
</p>

**The web dashboard** runs on your PC beside Altium (`eda-agent dashboard`). It places, routes and reviews the board you pick,
and carries the calculators, the simulation engines and the optional features.

<p align="center">
<img src="assets/web_calculators.png" alt="eda-agent web dashboard, Calculators tab: a microstrip solved by the 2D field solver, drawn to scale and checked against a published formula" width="880">
</p>

<p align="center">
<img src="assets/web_features.png" alt="eda-agent web dashboard, Features page: what is built in, installed or missing, with an installer" width="434">
<img src="assets/web_simulation.png" alt="eda-agent web dashboard, Simulation page: seven engines with their licenses and jobs" width="434">
</p>

## Documentation

The same pages, with search, are on the [website](https://morembedded.github.io/eda-agent/).

| Start here | What it covers |
|---|---|
| [Getting started](docs/GETTING_STARTED.md) | Install, updates, checking the setup, workspaces and profiles |
| [Features](docs/FEATURES.md) | How it works, the dashboards, the full feature list, example prompts |
| [Using the tools](docs/USING_THE_TOOLS.md) | Finding the right tool, bulk edits, modes, library work, Altium 365 |
| [Known limitations](docs/LIMITATIONS.md) | What can go wrong, how to recover, common errors |

| Design and libraries | What it covers |
|---|---|
| [Skills and rules](skills/README.md) · [Rule gate](docs/SKILLS.md) | House rules as `rules.yaml`, workspace overrides, what the gate refuses and when |
| [Profiles](docs/PROFILES.md) | House style per company or project: naming, rules, fab data, templates |
| [Design modes](docs/DESIGN_MODES.md) | Reference redraw, dev-kit derivative, schematic only, layout only |
| [Autonomous design](docs/AUTONOMOUS_DESIGN.md) | A full spec-to-board run from any MCP client |
| [NPI phase gates](docs/NPI_PHASE_GATES.md) | EVT, DVT and PVT checks, and which ones a tool can answer |
| [Part sourcing](docs/PART_SOURCING.md) | The part providers and what each one answers |
| [Fab and calculators](docs/FAB_AND_CALCULATORS.md) | Checking the fab package, bundled fab data, laminates |
| [IPC standards](docs/IPC_STANDARDS.md) | Standards catalogue, rule definitions, fab and IPC rule floors |
| [Router engines](docs/ROUTER_ENGINES.md) · [Rust compute](docs/RUST_COMPUTE.md) | The two routers, and the optional compiled core |
| [PCB render scenes](docs/render-scene.md) | A board render without lettering, and its scene for reuse |

| Analysis | What it covers |
|---|---|
| [Simulation engines](docs/SIMULATION.md) | Engines, jobs, comparing answers, writing a plugin |
| [PCB toolkit](docs/PCB_TOOLKIT.md) | Every calculator with its model, accuracy and sources |
| [Transmission lines](docs/SI_LINES.md) · [Routed nets](docs/SI_NETS.md) · [Eyes and SPICE](docs/SI_TIME.md) · [Board check](docs/SI_BOARD.md) | Signal integrity, from one line to the whole board |
| [Power tree](docs/POWER_TREE.md) · [PDN](docs/PDN.md) · [Thermal](docs/THERMAL.md) | Power budget and block diagram; supply drop and impedance; temperatures and hotspots |
| [EMI/EMC and RF](docs/EMC_RF.md) · [Hertzon](docs/HERTZON.md) | EMI pre-scan, openEMS, 3D FEM and planar solves |
| [SPICE models](docs/SPICE_MODELS.md) | Vendor model index, pin maps, LTspice decks |

| Integrations | What it covers |
|---|---|
| [Engineering tools](docs/ENGINEERING_TOOLS.md) | The `eng_*` family, Altium 365, and what is unverified live |
| [Altium's MCP server](docs/ALTIUM_MCP.md) · [Exports without Altium](docs/ALTIUM_MONKEY.md) | Altium's own server, and altium_monkey |
| [EDA backends](docs/BACKENDS.md) | Altium, KiCad and EasyEDA Pro |
| [macOS (KiCad)](docs/MACOS.md) | Install and connect on a Mac, with the KiCad backend |
| [Hardware CI](docs/HARDWARE_CI.md) | `eda-agent review --offline` as a CI gate |

| Reference | What it covers |
|---|---|
| [Tool reference](docs/TOOL_REFERENCE.md) · [Tool naming](docs/TOOL_NAMING.md) | Every tool with its arguments and maturity (generated) |
| [All options](docs/OPTIONS.md) · [Configuration](docs/CONFIGURATION.md) · [Config tab](docs/CONFIG.md) | Every setting, environment variables and paths, the switches in Altium |
| [CLI](docs/CLI.md) | Every `eda-agent` command |
| [Features and dependencies](docs/FEATURES_AND_DEPENDENCIES.md) | What each optional part offers, needs and is licensed under |
| [Token usage](docs/TOKEN_USAGE.md) · [Rows contract](docs/ROWS_CONTRACT.md) | What the tools cost, and filtered bulk reads and writes |
| [SDK coverage](docs/SDK_COVERAGE.md) · [Scripting coverage](docs/ALTIUM_SCRIPTING_COVERAGE.md) · [UI automation](docs/ui-automation.md) | How far into Altium the tools reach |

| Development | What it covers |
|---|---|
| [Development](docs/DEVELOPMENT.md) · [Contributing](CONTRIBUTING.md) | Architecture, tests, how to send a change |
| [Release verification](docs/RELEASE_VERIFICATION.md) · [STEP placement](docs/step-placement-verification.md) | What was checked live, and what was not |
| [Field notes](docs/AI_ALTIUM_FIELD_NOTES.md) · [Autonomy runbook](docs/ALTIUM_AUTONOMY_RUNBOOK.md) | How Altium behaves when it is driven |

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

## Disclaimer

**Use at your own risk.** `eda-agent` drives Altium Designer programmatically and can modify, save, or delete design data. An AI client operating it can issue rapid, irreversible changes. Before using this tool on any design:

- **Back up your project.** Commit to version control, copy the folder elsewhere, or both. Do not rely solely on Altium's own history.
- Expect the possibility of **data loss, corrupted documents, or Altium crashes**, especially on large boards, unusual object configurations, or untested API paths.
- Review automated changes before saving. Prefer working on a branch or a copy until you have trust in a given workflow.

This software is provided "as is", without warranty of any kind, express or implied. The authors and contributors are not liable for any damage to your designs, projects, data, or installation.

This project is not affiliated with, endorsed by, or sponsored by Altium Limited, the KiCad project, or EasyEDA. "Altium" and "Altium Designer" are trademarks of Altium Limited; "KiCad" and "EasyEDA" are trademarks of their respective owners. `eda-agent` is an independent community tool that interoperates with each of these applications through its own published API: Altium Designer via its scripting API, KiCad via its IPC API and command line, and EasyEDA Pro via its extension API.

## About

eda-agent is maintained in this fork by [MOREmbedded](https://github.com/MOREmbedded). It builds on, and tracks, the upstream [salitronic/eda-agent](https://github.com/salitronic/eda-agent) project. Thanks to everyone who has contributed to either, see the [contributors](https://github.com/MOREmbedded/eda-agent/graphs/contributors).
