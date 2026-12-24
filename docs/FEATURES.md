# Features

What eda-agent does, how it connects to Altium, and what a session with it looks like.

## How it works

![Your AI talks MCP to eda-agent on your PC, which drives your open Altium Designer through a script loop; simulators run as separate, optional programs](../assets/how_it_works.svg)

- Altium Designer stays open and in full control of your design
- A DelphiScript polling loop runs inside Altium's scripting engine
- `eda-agent` (Python, launched by your MCP client) sends commands via file-based IPC
- Altium executes, writes a response, and returns to polling
- You see the changes happen live in Altium

This is **not** a batch tool that opens a project, runs a script, and exits. It's a live connection for as long as you want it (conversational design review, guided refactoring, ad-hoc BOM queries, "what nets does this resistor connect to?"), all on the project you currently have open.

## Dashboard

Two windows show what eda-agent is doing: a status window inside Altium, and a web dashboard in your browser.

### The status window in Altium

<img src="../assets/dashboard.png" alt="eda-agent status window in Altium, Log tab with the commands of a board review" width="240"> <img src="../assets/status_perf.png" alt="eda-agent status window, Perf tab with totals per command" width="240"> <img src="../assets/dashboard_config.png" alt="eda-agent status window, Config tab with the AI permission switches" width="240">

The status window opens with the bridge and stays beside your design, in the same dark look as the web dashboard.

- **Header**: a status dot and state (Idle, Running, Paused), the version of the scripts Altium runs, and a toolbar: open the web dashboard, pause the bridge, start the auto-off countdown again, clear the log, turn saving on or off, and disconnect.
- **Figures**: uptime, requests, the time Altium spent on them, and the time left before the bridge switches itself off when nothing calls it.
- **Log**: every command as it runs, newest at the top, with its time in ms and request id, coloured by speed and by outcome. Filter it by text, hide the 30-second keep-alive pings, or show only the slow commands and the errors. **On top** keeps the window in front of Altium.
- **Perf**: totals per command for the session: how often it ran, its average and its longest time.
- **Config**: what the AI may do (edit designs, delete, close documents, drive menus, dialogs and keys) and view options (keep the board in view, mil or mm, the component value format). Changes apply at once and are kept across restarts.
- **Stats**: the tokens the AI spent on the EDA tools, estimated, by tool for this session, for today and for the whole workspace.

Disconnecting stops the bridge cleanly and saves nothing, so unsaved edits stay open in Altium. The command at the bottom of the window starts the web dashboard by hand.

### The web dashboard

![eda-agent web dashboard, Calculators tab: a microstrip solved by the 2D field solver, drawn to scale and checked against a published formula](../assets/web_calculators.png)

A local page at `http://127.0.0.1:8766` (start it with `eda-agent dashboard --port <n>` if that port is taken), started by the MCP server and opened by the globe button on the status window. Pick one of the boards open in Altium at the top left; the tabs work on it:

- **Place**, **Route** and **Review**: the board drawn live, the placer and router proposing in blue before anything is written to Altium, and the problems worked through one by one, each cross-probed into Altium with a click.
- **Library** and **Assemble**: where each part comes from, with a symbol and footprint preview, and a hand-assembly list line by line.
- **Engines** and **Tools**: what the placer and router are doing, and any tool run by hand.
- **Workspace** and **Usage**: the profile in effect with its settings, design rules, ERC sets and templates, and the tokens the AI spent on the tools.
- **Calculators**: the 44 calculators of the [PCB toolkit](PCB_TOOLKIT.md), each showing its model, its measured accuracy and its sources (above).
- **Simulation**: the engines, each with its license and jobs, a Touchstone file check, and a transmission line from the eddy-current solver. See [Simulation engines](SIMULATION.md).
- **Features**: everything built in, installed, missing or switched off, with what each part offers and needs, and an installer. See [Features and dependencies](FEATURES_AND_DEPENDENCIES.md).

<img src="../assets/web_features.png" alt="eda-agent web dashboard, Features page: what is built in, installed or missing, with an installer" width="49%"> <img src="../assets/web_simulation.png" alt="eda-agent web dashboard, Simulation page: seven engines with their licenses and jobs" width="49%">

**Find** (Ctrl K) jumps to a part, a net, a problem or a command. The page follows the system's light or dark theme, or the one set in the Workspace settings. The older review dashboard is still at `/classic`.

## Demo

Claude Code with eda-agent designs a round 54 mm, 4-layer RGB LED display board in Altium Designer from a written spec to manufacturing files. It builds a project library from scratch, with a symbol, footprint, 3D model and part numbers for every part. It then draws the schematic, places 61 LEDs in rings, routes the USB pair at 90 ohms, pours stitched ground, gets DRC clean and writes the Gerbers, drill, BOM, pick-and-place and STEP files. A correction round follows: a review prompt lists issues from the first pass, and Claude reroutes the whole USB pair as a coupled differential pair, gives every part a realistic 3D model from its datasheet drawing and finishes the schematics with title blocks. The result would still get a manual tweaking pass before prototyping, but it is already at a very good stage.

[![eda-agent demo: a round RGB LED board from spec to Gerbers in Altium Designer](../assets/demo_round_led.jpg)](https://youtu.be/JnQsJlrpzBM)

Claude Code with eda-agent draws a 12 V to 3.3 V, 2 A step-down supply around the TI TPS62130 in Altium Designer from one sentence. It fetches the datasheet, sizes the inductor, capacitors and feedback divider from it, builds the symbols, draws the schematic and verifies the netlist.

[![eda-agent demo: a schematic from a one-line spec in Altium Designer](../assets/demo_schematic.jpg)](https://youtu.be/ZwF9c97ZS6Y)

## Everything it does

### The tools

- **About 850 tools on the default Altium backend** (about 1,000 with KiCad registered as well) across application, project, library, schematic/general, PCB, and design-agent categories. Three more, the [NPI phase gates](USING_THE_TOOLS.md#npi-phase-gates), are off until you ask for them
- **Generic primitives** (`obj_query`, `obj_modify`, `obj_create`, `obj_delete`, `obj_run_process`) that work on almost any schematic or PCB object type via late-binding, avoiding per-type handler proliferation. They reach **1626 of the 2207 properties Altium's own SDK declares (73.7%)** across 46 object types, measured against `Altium.SDK.Interfaces.dll` rather than estimated: `eda-agent sdk-coverage` prints the figure and names every property still out of reach. See [SDK coverage](SDK_COVERAGE.md)
- **Every tool takes a list**: give nearly any tool `items`, a list of its own arguments, and the whole list is one call, one request to Altium and one undo step (`pcb_place_arc(items=[...])` places twenty arcs that one Undo takes back). The reply gives each item's result in order. Some tools take their list directly: `pcb_place_tracks`, `pcb_place_vias`, `pcb_move_components`, `sch_place_wires`, `sch_place_components`, `sch_set_components_parameters`, `lib_add_pins`, `proj_get_connectivity_many`, `sim_attach_primitives`. Typical wall-time savings: 10 to 100x on multi-item edits
- **Bulk-tool nudge**: when a singular tool is hit 2 to 3 times in 10 s, the response carries a `_hint_bulk` field pointing at the batch variant. Clients that missed the bulk tool in the docstring learn about it at runtime

### Review and checks

- **Design review snapshot**: `design_review_snapshot` bundles 8 to 12 review reads (project info, components, nets, rules, diff, messages, stats, unrouted, BOM) into a single call. One LLM turn instead of a dozen
- **Design-lint sweep**: `design_lint_report` runs 31 audit checks in one IPC pass and returns a structured violation list - schematic-side (component-parameter visibility per class, power-port orientation, floating ports, multi-output / no-driver nets, duplicate designators, off-grid components) and PCB-side (DNP variant components, tented-via ratio, near-miss track endpoints, signal vias without nearby return via, via antennas, removed pad shapes, components outside outline, pads too close to board edge, invalid polygon regions, optional DRC). Each check is also exposed as a standalone `audit_*` MCP tool; the classic dashboard (`/classic`) has a one-click Lint panel under Status → Health that calls `/api/lint` and groups results by Schematic / PCB
- **Sch <-> PCB netlist crossref**: `obj_crossref_net(net_name)` compares the schematic pin list against the PCB pad list for the same net. Catches ECO drift, stale post-fabrication routing, phantom nets from port/sheet-entry rename conflicts. `in_sync` flag + `sch_only` / `pcb_only` diff
- **Schematic audit**: `design_audit_schematic` returns structured `{overlaps, wire_crossings, stacked_ports}` for the active schematic - pairs of components whose bboxes intersect, wire segments crossing a non-endpoint component body (real Pascal-side `Vertex.*` + `BoundingRectangle.*` accessors), and clusters of 3+ rail glyphs of the same net. Each violation carries enough geometry for the planner to compute a corrective move. Programmatic feedback loop without needing a visual snapshot
- **Datasheet-first discipline**: every component-surfacing response (`pcb_get_components`, `proj_get_bom`, `proj_get_component_info_many`, `proj_find_component`, `lib_search`, `design_review_snapshot`, `sim_get_readiness`) carries a `_datasheet_guidance` block with per-part vendor search queries. `app_attach` / `app_ping` carry a `_system_reminder` on their first call and every 10th after it (`EDA_AGENT_REMINDER_EVERY` sets the interval), so every MCP client that connects sees the rule at session start and again later. LLM-fabricated datasheet values are forbidden; WebFetch/WebSearch are called out by name
- **Fab output verification**: `pcb_check_fab_output` reads an exported Gerber/Excellon package back and compares it against the live board - copper layer count vs the stackup, outline size, drill hits vs pads and vias, and minimum drill/feature against your fab's limits. Closes a loop that was open: eda-agent could write a fab package but never read one. See [Checking the fab package](FAB_AND_CALCULATORS.md#checking-the-fab-package)
- **Fab and IPC rule floors, on demand**: `pcb_rules_fab_floors` holds the board's rules against one fab build's published minimums and the profile's IPC class floors, rule by rule with the quote behind each floor, and with `apply=True` raises only board-wide rules that sit below. See [IPC standards](IPC_STANDARDS.md)

### Schematic and board editing

- **Schematics drawn from a hand template**: the LLM plans the sheet the way an engineer draws it, every coordinate on the grid (rails as straight wires, capacitors hanging to ground, a divider whose midpoint runs straight to its pin), writing wires through pin anchors such as `U1.EN`. `sch_preview_template` checks the template and draws it to a PNG without touching the sheet; `sch_draw_template` places the parts, reads their pins back, checks the wiring against those pins and the plan's nets, refuses a short or a misplaced part before the first wire, then draws the wires, power ports and labels and stamps the part data. On EasyEDA, `easyeda_emit_template` and `easyeda_emit_template_connections` do the same in two passes
- **Canonical circuit blocks**: `design_add_circuit_block` folds a whole block into a `DesignPlan` in one call, allocating refdes, wiring every pin to the right net and tagging power / ground and roles. Twelve of them: `decoupling`, `pullup`, `pulldown`, `series_resistor`, `voltage_divider`, `rc_lowpass`, `rc_highpass`, `led_indicator`, `crystal`, `pi_filter`, `mosfet_low_side`, `mosfet_high_side`. Naming-agnostic: you supply the part identities, it owns only the wiring pattern. `design_list_circuit_blocks` returns each one's parameter contract, so the planner never guesses a parameter name
- **Design agent surface**: MCP tools (`design_get_discipline`, `design_snapshot_inventory`, `design_validate_plan`, `design_audit_schematic`, `design_validate`) that let an MCP-client LLM produce a structured `DesignPlan` JSON, audit the drawn sheet for layout problems, and validate ERC + connectivity. Datasheet-first, NDA-isolated by construction
- **Atomic-parts contract**: every existing-status Part must carry `mpn`, `footprint`, `datasheet_url`; the inventory snapshot exposes those fields per component; `design_validate` emits `atomic_parts` warnings when the contract is missed. Aligns with the KiCad Atomic / Digi-Key Library / atopile / JITX convention
- **Annotation runs silently**: `proj_annotate` designates components without popping the annotate dialog
- **Compare and import**: `pcb_compare_boards` and `sch_compare_sheets` list what differs between two boards or two sheets, and `pcb_import_dxf` brings a DXF or DWG onto the board, each of its layers to a mechanical layer of its own
- **Outputs, drawings and shared sheets**: `proj_outjob_outputs` lists and edits an OutJob's outputs, `proj_update_drawing` brings a Draftsman drawing up to date, `sch_place_device_sheet` places a device sheet, and `proj_vcs_status` reads a project's version control state
- **Rigid-flex and route clean-up**: split a board into layer stack regions, give each region its own stack (a flex stack with fewer copper layers), add and edit bend lines with radius, angle and fold order, and run Altium's Gloss or Retrace on chosen nets with the track count and length reported before and after
- **Layer stack manager**: the whole physical stack with Z heights and finished thickness, dielectric and solder mask settings (Dk, Df, thickness, stiffener), layers inserted above or below a chosen layer, impedance profiles created and set per layer, and each via's protection structure and back drilling
- **Board output and editor settings**: the Gerber and print setup saved in a board, Testpoint Style rules, the coarse visible grid factor and each grid's unit, what pasting keeps and the paste array, confirmations, auto-pan and netlist-load behaviour, display fonts and colours, more schematic preferences, a pad's drill type, and sheet reference zones for every part, label and port
- **Impedance from Altium's own solver**: `pcb_get_impedance_profiles` reads the profiles in the board's Layer Stack Manager rather than recomputing them, so the number quoted is the one Altium will fabricate to
- **Net colour highlighting**: give board nets a colour and draw them in it, or copy each net's project (schematic) colour onto the board so both highlight alike
- **Editor and project settings, read back**: board grids and the sheet's electrical grid, board and schematic editor preferences, auto-save, and project options (net identifier scope, output path, pin swapping). Every value written is read back, and one that did not take is reported in `not_applied`
- **Logo / artwork on the board**: `pcb_place_image` turns a PNG or BMP into PCB region primitives (silkscreen logo, QR code, artwork). The image is decomposed into non-overlapping rectangles rather than traced outlines, so nothing is approximated away from the source art and holes need no special handling. Plans by default (`dry_run=True`) and reports the primitive count first, because anti-aliased artwork can decompose into thousands of pieces, with a `max_regions` cap that a photograph will hit immediately. Verified on a live board: an asymmetric test glyph was placed and read back to confirm scale, origin corner and layer, and that the art is neither mirrored nor flipped

### Libraries and parts

- **New parts in large steps**: `lib_open_library` opens a library with units, grids and hidden pins set from the profile; `lib_plan_part` and `lib_plan_batch` find the symbol and footprint to reuse and write the name and description the way the library does; `part_get_pinout` takes the pin list from vendor data; `lib_finish_symbol` and `lib_finish_footprint` fill pin descriptions and copy the marks of a reviewed part; `lib_verify_item` checks the item against every house rule, and `lib_presave_check` answers READY or BLOCKED before Save to Server (overlaps, pins against the server copy, use in every Altium 365 project). See [Using the tools](USING_THE_TOOLS.md)
- **Where a library item is used**: `altium365_scan_where_used` reads the managed parts of every project and release of a workspace into an offline index, and `altium365_where_used` answers from it for any number of items at once. It says "not used" only when every project was read. See [Engineering tools](ENGINEERING_TOOLS.md)
- **Mask and paste shapes, pictures, generic models**: a pad's own mask or paste shape is read and can be reset (`lib_set_pad_properties`), `lib_render_symbol` draws a symbol as SVG or PNG, and `lib_bodies_to_generic` turns extruded bodies into STEP models
- **Symbol and footprint preview**: `lib_preview_part` draws a library part's symbol and footprint as SVG before it is placed, without opening or changing anything in Altium; the dashboard's Library pane has the same lookup over the scanned Altium 365 library
- **3D bodies and STEP models in footprints**: `lib_set_3d_body` edits a body already in a footprint, `lib_create_3d_model` builds one from a package drawing (extruded when neither CadQuery nor FreeCAD is installed, and it says so), `lib_export_3d_model` writes it out, and `lib_extract_embedded_models` gets the ORIGINAL STEP files back out of a `.PcbLib` with Altium closed
- **Headless library reads**: `lib_read_pcblib_headers` parses a `.PcbLib`'s footprint names, pad counts, heights and descriptions straight out of the OLE container with Altium closed (the `.SchLib` side already backs the `altium_local` provider and the offline review). Pad geometry stays a live read: it lives in Altium's binary primitive region, which this project does not reverse-engineer without ground truth
- **Engineering tools**: IPC-7351B footprint calculation and library validation (offline and against a live SchLib/PcbLib pair), owner naming/rules policies, design-intent validation, LTspice batch runs, pre-ECO schematic/PCB diff, and read/write access to an Altium 365 workspace by **either route**: through Nexar, or straight to the workspace's own GraphQL API. The direct route reaches what Nexar does not proxy (comments, threads, tasks, workflows, script executions), and `altium365_describe_type` introspects the live schema so a field is discovered rather than guessed. Full detail, including which parts are offline-tested versus unverified against live Altium/Nexar, is in [Engineering tools](ENGINEERING_TOOLS.md)

### Simulation and analysis

- **Simulation engines**: every simulator is an engine behind one job model. `sim_job_run` runs a problem (an S-parameter file to check, a line cross-section, a 3D field model) on this project's own solvers, scikit-rf, openEMS, Hertzon, FYPA or FYTA, keeps each engine's answer in the job's folder, and `sim_job_compare` sets them side by side with their spread. The dashboard's Simulation page does the same by hand. Other packages add engines through an entry point. See [Simulation engines](SIMULATION.md)
- **Power integrity (PDN)**: `sim_pdn_ir_drop` solves a power net's real copper (pours, planes, tracks, via barrels) for the voltage at every load pin, current density and Joule loss, and flags overloaded tracks and vias. `sim_pdn_impedance` solves the power/ground plane pair as a field cavity with every decoupling capacitor and its mounting inductance, and reports where the rail exceeds its target impedance. See [PDN analysis](PDN.md)
- **Power tree planning**: `design_calc_power_tree` gives the typical and maximum current and power of every rail in every operating mode, minimum and maximum voltages, losses, average power and battery life, checks regulator and load limits, draws a block diagram per mode, and reads and writes LTpowerPlanner III files. `design_plan_power_tree` drafts the tree from the open schematic. See [Power tree](POWER_TREE.md)
- **Thermal analysis**: `sim_thermal_analysis` solves the board's steady temperature field in 3D from the power each part dissipates: the real copper of every layer, plated holes, anisotropic laminate, natural or forced convection and radiation. It reports the peak, hotspots, each part's pad, junction and case temperature against its limit, the hottest unpowered parts, a heat balance and a grid-convergence error estimate, and writes a heat map per layer. Checked against exact solutions. See [Thermal analysis](THERMAL.md)
- **Second opinions on power and heat**: the job kinds `pdn-dc` and `board-thermal` run this project's solvers beside FYPA and FYTA, separate finite-element programs that read the `.PcbDoc` by themselves, and set the answers side by side. See [PDN](PDN.md#a-second-opinion-from-fypa) and [Thermal](THERMAL.md#a-second-opinion-from-fyta)
- **Transmission lines and stackup planning**: `si_line_model` gives a trace's or a pair's wideband model from its numbers or a stackup layer (eddy-current R and L with the planes, causal dielectrics, roughness, impedances, delay, loss, crosstalk, a Touchstone file); `si_stackup_plan` gives every signal layer's width and pair gap for target impedances, compares them with Altium's impedance profiles and can write them. See [Transmission lines](SI_LINES.md)
- **Routed nets and pairs**: `si_board_snapshot` reads the board and stackup once (and says when the board has changed since); `si_net_channel` models a routed net or pair end to end (sections, vias, stubs) for S-parameters, TDR, delay, loss, skew and mode conversion, finds the nets routed beside it and their near-end and far-end crosstalk, finds where the route crosses a split or gap in its reference plane, and works out the Altium rules that hold it to its targets. See [Routed nets and pairs](SI_NETS.md)
- **Eyes and SPICE models**: `si_channel_eye` gives the eye of a channel by convolution (with the worst-case eye) and in ngspice or LTspice through a passive macromodel, with IBIS or explicit driver and receiver ends; `si_spice_model` writes any Touchstone channel as a SPICE subcircuit with an LTspice symbol; `si_ibis_models` lists an IBIS file's buffers. See [Eyes and SPICE models](SI_TIME.md)
- **Board signal integrity**: `si_board_check` checks every high-speed net and pair of a board against its target's limits, places each fault on the board, writes a report and findings file, takes copper temperature from the thermal analysis, and highlights or marks the failures in Altium; the Simulation page shows which snapshot and job each result came from and whether the board has changed since. See [Board signal integrity](SI_BOARD.md)
- **EMI/EMC pre-scan and openEMS**: `sim_emc_prescan` finds fast tracks crossing a plane split, near the board edge or changing layer with no return via, and estimates radiated emission against CISPR 32 or FCC Part 15 lines with no external program. `sim_em_build_model` and `sim_em_run` solve a few nets in openEMS for S-parameters and antenna patterns, with a choice of openEMS's CPU and GPU engines where the installed version has them. See [EMI/EMC and RF](EMC_RF.md)
- **Hertzon (3D FEM and planar)**: `sim_hertzon_describe` and `sim_hertzon_solve` solve a project made in Hertzon (antennas, filters, waveguides, PCB structures) full-wave with adaptive meshing, set its variables and band per run, and check the S-parameters and the mesh convergence; its planar method-of-moments designs run the same way. Hertzon runs as its own program. See [Hertzon](HERTZON.md)
- **SPICE simulation workflow**: `sim_get_readiness` audits every component and partitions into ready / needs-primitive / needs-file. `sim_attach_primitives` sets SpicePrefix + Value on passives. `sim_attach_model` links a vendor `.mdl` / `.ckt`. `sim_run` dispatches the simulator. Built-in guardrail: never fabricate a SPICE model file, fetch the vendor one
- **SPICE model library and LTspice round trip**: `sim_scan_models` indexes vendor model files and LTspice symbols, `sim_find_models` finds them by MPN, `sim_get_pin_map` matches symbol pins to model nodes by name, and `eng_ltspice_export` and `eng_ltspice_compare_schematic` carry a deck to the LTspice GUI and check an LTspice schematic against the Altium one. See [SPICE models and LTspice](SPICE_MODELS.md)

### Without Altium

- **Exports without Altium**: `proj_export_offline` makes a review bundle, BOM, placement list, netlist, drawings, Gerber or IPC-2581 from a saved project through [altium_monkey](ALTIUM_MONKEY.md), a separate program, with Altium closed

### Speed

- **Fast and compile-cached**: the polling loop runs at a 10 ms interval in active mode, which bounds the bridge's own latency rather than describing what a call costs - measure yours with `eda-agent perf`, which joins the two timing logs and separates time spent inside Altium from time spent getting there. `SmartCompile` caches `DM_Compile` with a 2 s TTL so a multi-read review pays for one compile instead of a dozen. Explicit `proj_force_recompile` + `proj_get_compile_freshness` probes for cases that need a guaranteed-fresh netlist (e.g. after user edits)
- **Persistent polling loop**: one script start, then a 10 ms poll interval in active mode (30 ms idle), so the loop is not what a call waits on
- **Deferred save for speed**: mutations mark documents as modified in memory; disk writes happen on explicit `app_save_all`, and `app_detach` saves the documents that were edited. A clean document is never rewritten, and edits are not slowed by a save each
- **Focus-independent PCB access**: every PCB handler falls back to `GetPCBBoardByPath` when `GetCurrentPCBBoard` returns nil (user has a sch tab focused). No more misleading "No PCB document is active" when the PCB is right there
- **Optional Rust compute**: `eda-agent --compute rust` (or `EDA_AGENT_COMPUTE=rust`) runs the routing planner's grid search in a compiled wheel built from `rust/eda_agent_compute`, which is about 16x faster on a 1090-pad board at a 10 mil grid, with byte-identical results. Python stays the default and the wheel is optional. See [Rust compute](RUST_COMPUTE.md)

### Setup, control and logs

- **Two dashboards**: a status window inside Altium (state, figures, the command log coloured by speed and outcome, per-command performance, the permission switches, token use, and a toolbar to pause, keep awake, stop saving and disconnect) and a local **web dashboard** (`127.0.0.1:8766`) that places, routes and reviews the board, with calculators, simulation engines and the features list. Both are described under [Dashboard](#dashboard). The web dashboard starts with the MCP server; the older review view, with its coverage gauges and issue queue in one bundled IPC round-trip (`project.dashboard_snapshot`), stays at `/classic`
- **Owner profiles**: per-workspace house style (footprint-authoring defaults like pad corner rounding, design rules, fab/stackup profiles, naming conventions, schematic units/grid, project templates), auto-discovered from a project-local `.eda-agent/profile/` or a centrally-switched `eda-agent profile-use <name>`. See [Profiles](PROFILES.md)
- **Features and dependencies**: `eda-agent install-deps --all` installs every optional part in one command (pip packages, the Rust wheels built from the checkout, GPL engines in their own environment) and lists the steps for programs it cannot install. `eda-agent features`, the `app_features` tool and the dashboard's Features page show each feature's state, what it offers, and every dependency with its version and license. See [Features and dependencies](FEATURES_AND_DEPENDENCIES.md)
- **Drives the GUI where there is no API**: a great deal of Altium exists only as menus and dialogs. `app_menu` clicks through the real menu bar by name (and lists what a menu holds, so paths are discovered rather than guessed); `app_list_open_dialogs` reports what is on screen, what it says and whether Altium is stuck; `app_ui` sets checkboxes, fields, dropdowns and grid rows; `app_press_dialog_button` presses one button; `app_drive_dialogs` answers a whole sequence reactively. **None of it uses the bridge**, only Win32 and the accessible layer, so it keeps working while a modal has the scripting engine blocked, which is exactly when you need it. `app_menu` with `how="drive"` fires a menu command and answers its dialogs in the same call, because a command that opens a modal blocks the bridge and a second call would never arrive. The driver decides from what is on screen rather than from a script, stops on any dialog it cannot classify, and gates the press that changes the design behind `allow_commit`. Dialog text that Altium paints into handle-less controls is recovered by OCR and labelled as read from pixels, not text
- **Health and doctor preflight**: `eda-agent health` (offline checks: workspace dir, pointer file, bundled scripts) and `eda-agent doctor` (full preflight talking to Altium: process running, script polling responsive, version match, a read-only command canary, optional `--library` lib-path checks). `--json` for machine-readable output
- **Activity logs**: every command is appended to `workspace/activity.log` (one CSV line per command: timestamp, duration, command name, status, response size and the first 200 characters of the response; `EDA_AGENT_REPLY_DIR` names a folder that keeps every reply whole). The bridge also writes `bridge_trace.log` for IPC-level diagnostics. On the Python side, a rotating, size-capped, secret-redacting JSON-lines log (`%USERPROFILE%\EDA Agent\logs\eda_agent.log` by default) runs alongside the server's existing stderr logging - see [Configuration](CONFIGURATION.md#configuration)
- **DelphiScript trap linter**: `scripts/altium/lint.py` (wired into `build.py`) scans the Pascal sources for known parser hazards - `Cardinal()` casts, malformed hex literals, empty `.Add('')` arguments, braces inside comments, fixed-size arrays as function locals, reserved-word identifiers - and fails the build before a bad deploy
- **pip-installable**: no admin, no installer, no touching Altium's config

## Example use cases

### Full-project design review

> *"Do a design review of the PoE front-end. Pull the snapshot, fetch the TPS2372 and TL072 datasheets, and flag anything that doesn't match."*

One `design_review_snapshot` call gives the AI project info, design stats, components, nets, rules, diff, messages, board stats, and BOM, plus a datasheet-fetch checklist. The AI then grounds every recommendation in the vendor datasheets it actually pulled. 8 to 12 separate queries collapse into one tool call.

### Schematic review

The AI reads your schematic live. Ask it anything a reviewer would:

> *"List every component connected to the 3V3 rail and flag anything whose datasheet limit is below that."*
>
> *"Find all net labels that appear only once across the whole project. Those are probably typos."*
>
> *"What's driving the /RESET net? Walk the connectivity and tell me where it resets and how."*
>
> *"Do any two components share a designator prefix with gaps in numbering (e.g. R1, R2, R4)? Re-annotate or tell me what's missing."*
>
> *"Compare the focused schematic to the version from 3 weeks ago. What parameter values changed?"*

Behind that, the AI calls tools like `obj_query(object_type="eSchComponent", scope="project")`, `proj_get_connectivity_many(designators=[...])`, `proj_get_nets(...)`, `obj_modify(...)`, and so on. You watch Altium repaint as it works.

### Sch ↔ PCB drift detection

> *"Run `obj_crossref_net` on POE_PG. The PCB seems to have R7 on this net but I'm not sure the schematic still does."*

The response shows sch pins, PCB pads, matched count, and the diff in each direction. A non-empty `pcb_only` list means the board was fabricated from an earlier schematic revision and a later edit broke the post-ECO merge; catch this before the next ECO push rips routed connections. `in_sync: false` plus the exact diff tells you which port or sheet-entry rename to undo.

### SPICE simulation setup

> *"Set this schematic up for an AC sweep. Attach SPICE primitives to every passive, fetch vendor SPICE models for the op-amps, and tell me if any part can't be simulated."*

`sim_get_readiness` partitions the design into `ready` / `needs_primitive` / `needs_file`. The AI batches primitives onto every passive in one `sim_attach_primitives` call, searches vendor sites for the IC models, attaches them with `sim_attach_model`, and reports any holdouts. It will not fabricate a SPICE model file; the rule is baked into the tool response.

### Library hygiene

> *"Open `Resistors.SchLib` and report every component missing a Value, ManufacturerPart1, or Description parameter. Fill in the missing Description from the datasheet URL if present."*
>
> *"Diff our `Caps.SchLib` against `Caps_vendor.SchLib` and tell me what's new or changed."*
>
> *"Create a new 48-pin symbol for STM32F411 with this pinout table."*

The last one uses `lib_add_pins`: one call places the whole pinout in a single transaction instead of 48 LLM turns.

### PCB spot-checks

> *"Any unrouted nets on the board?"*
>
> *"What's the total trace length for the USB differential pair, split by layer?"*
>
> *"Show me all vias on the 12V net and their drill sizes."*
>
> *"Run DRC and summarize the violations by severity."*
>
> *"What does the `Clearance_HV` rule actually enforce: clearance value, scope expressions, priority?"*

That last one uses `pcb_get_rule_properties`, which returns the actual numeric gap / widths / impedance targets, not just rule metadata.

### Bulk changes

> *"Every 0402 resistor with value 10k, set its Tolerance parameter to 1% and Voltage to 50V."*
>
> *"Rename the net OLD_CS to SPI_CS across every sheet in the project."*
>
> *"Move C1-C20 into this 200-mil grid layout pattern."*

A list given to `obj_modify`, `pcb_move_components` or `sch_place_components` (or as `items` to any other tool) finishes the whole operation in one call and one undo step.
