# Altium's MCP server

Altium Designer 26.5 and later can run an MCP server of its own: the **MCP Server**
extension. It answers schematic questions from inside the application, from the compiled
model, so it needs no script. eda-agent finds it, talks to it as an MCP client, and uses
it next to its own tools. When the extension is not there, eda-agent carries on with its
own tools.

## What each one does

| | Altium's MCP server | eda-agent |
|---|---|---|
| Schematic data | Project summary; a sandboxed query over components, pins, nets, net classes, differential pairs, variants, hierarchy and parameters; answers are compact | Component, connectivity and hierarchy reads through the DelphiScript bridge |
| ERC | Compile and run ERC, list violations, read the ERC configuration | `proj_compile`, `proj_get_erc_violations`, ERC levels from a profile (`proj_erc_*`) |
| Highlighting | Zoom to and select components, nets or pins | `proj_cross_probe` |
| Altium 365 | Project history, stored revisions, comments on schematic objects | Workspaces, the managed library and releases (`altium365_*`) |
| Symbols | Create, validate and update a symbol in the open library editor, with a review table | `lib_*` symbol tools, house-style checks, A365 drafts through Nexar |
| Schematic editing | Experimental, off by default | `sch_*` placement and wiring |
| PCB, footprints, 3D, BOM | None | Full PCB, footprint and 3D tools; SI, PDN, thermal, EMC; placer and router; calculators |

Altium's server reads the **compiled** model. Wires, ports, buses, net labels and
coordinates are not in it; ERC inspects those and reports them as violations. Its answers
reflect the last compile, so run ERC (which compiles) after editing.

## Setting it up

1. Check that the licence has the MCP features under **License Management**. The design
   connector needs *Altium Designer MCP*; the **SCH Library** connector needs the MCP
   add-on feature.
2. **Extensions and Updates**: search for *MCP Server*, install it, restart Altium
   Designer.
3. **Preferences > Data Management > MCP Server**: tick **Enable MCP Server**. Under
   **Client Connections**, open the **Claude** tab and click **Install**. That writes the
   connector entries into the Claude configuration files, and those entries are what
   eda-agent reads.
4. In your AI client, ask for `altium_mcp_status`. It reports what it found and whether
   the connectors answer.

If Install cannot reach your client's configuration, copy the block shown on that
preferences page into a JSON file and set `EDA_AGENT_ALTIUM_MCP_CONFIG` to its path.

**Experimental Tools** on the same page adds the sheet editing tools. They also need beta
features on your Altium account, and Altium may change their names and arguments between
releases.

## Where eda-agent looks

In this order:

1. The file named by `EDA_AGENT_ALTIUM_MCP_CONFIG`. Every server in it is taken as
   Altium's.
2. Claude Desktop: `%APPDATA%\Claude\claude_desktop_config.json`, the per-profile
   `%LOCALAPPDATA%\Claude-Data\<profile>\claude_desktop_config.json`, and the Microsoft
   Store build.
3. Claude Code `~/.claude.json` (global and per project), VS Code `mcp.json`, and Codex
   `~/.codex/config.toml`.

An entry counts as Altium's when its name is one of the two connectors (*Altium Designer
MCP*, *SCH Library*) or when its command is an MCP program inside an Altium folder. A
server that only mentions Altium in its name, such as a third-party one, is listed under
`ignored` and never called. `altium_mcp_status` also reads Altium's
`ExtensionsRegistry.xml`, so it can tell "not installed" apart from "installed but not
connected".

## The tools

| Tool | What it does |
|---|---|
| `altium_mcp_status` | Lists the connectors found, where they came from, whether they answer and how many tools each offers. If the extension is missing, it gives the setup steps and the eda-agent tools to use instead. |
| `altium_mcp_tools` | Lists Altium's tools. Each is marked `read`, `write` or `destructive`, flagged if experimental, and paired with the eda-agent tools that do the same job. |
| `altium_mcp_call` | Runs one of Altium's tools. Reads run at once. Writes need `confirm=True`. |

Start a conversation with `ad_schematic_summary_details`; Altium's query tool
(`ad_schematic_script_run`) expects it first. With several Altium Designer instances
open, `switch_altium_instance` lists or switches them, or `EDA_AGENT_ALTIUM_MCP_INSTANCE`
pins eda-agent to one.

## Safety

- **Classifying tools.** Each tool's class comes from the read-only and destructive hints
  Altium attaches to it. A tool without hints is classed by the verbs in Altium's tool
  reference. A tool that fits neither is treated as a write.
- **Writes.** Comments, symbol creation and sheet edits are sent only with `confirm=True`,
  and never when `EDA_AGENT_READONLY` is set. A destructive tool, such as deleting a
  comment or clearing a sheet, says in its preview that it cannot be undone.
- **What symbol creation saves.** It saves the library document it builds into, but it
  never releases anything to the workspace.
- **Screenshots.** They are saved as files under the temp folder (`eda-agent\altium-mcp`),
  and the answer gives the file's path. No image data goes into the conversation.

## Sessions and timing

Each connector starts once. Its session stays open for later calls and closes after
`EDA_AGENT_ALTIUM_MCP_IDLE_S` seconds with no request (600 by default). One call may take
`EDA_AGENT_ALTIUM_MCP_TIMEOUT_S` seconds (120 by default). Tool lists are cached for five
minutes; pass `refresh=True` to fetch them again. `EDA_AGENT_ALTIUM_MCP=off` turns the
integration off.

## Status

Tested against a stand-in bridge that names and annotates its tools the way Altium's
tool reference does. **Not yet run against a real Altium MCP Server**: its exact connector
names, transport and tool arguments will be checked on the first live connection.
