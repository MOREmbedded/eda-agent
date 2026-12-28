# SPDX-License-Identifier: Apache-2.0
"""Every setting a user can change, described in one place.

``scripts/gen_options_reference.py`` turns this, together with what the
code itself declares (the CLI parser, the Config-tab choices, the
workspace.json keys, the profile file keys, the part providers' credential
variables), into ``docs/OPTIONS.md``. Nothing here is read at run time.

The descriptions are hand-written because a variable name does not say
what it is for. Whether the list is complete is not left to the writer:
``tests/test_options_reference.py`` scans the source for every
``EDA_AGENT_*`` name and fails on one missing here, or on an entry here
that the code no longer reads.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EnvVar:
    name: str
    group: str
    default: str
    description: str


#: Section order in the reference.
GROUPS = (
    "Server and tool surface",
    "Workspace and Altium bridge",
    "Safety and what the AI may do",
    "Web dashboard",
    "Logs and token usage",
    "Profiles, policies and design modes",
    "Altium 365 and Nexar",
    "Parts, libraries and datasheets",
    "Simulation",
    "3D models and Altium SDK",
    "KiCad and EasyEDA Pro",
    "Updates and development",
)

ENV_VARS: tuple[EnvVar, ...] = (
    # ---- Server and tool surface ----------------------------------------
    EnvVar("EDA_AGENT_BACKEND", "Server and tool surface", "altium",
           "Which EDA tool to drive: `altium`, `kicad`, `easyeda`, or `both` "
           "(Altium and KiCad together). Same as `--backend`."),
    EnvVar("EDA_AGENT_TOOLSET", "Server and tool surface", "full",
           "`minimal` advertises only `tool_catalog` and `tool_invoke`, for "
           "MCP clients that cap the tool count. Every tool stays reachable. "
           "Same as `--toolset`."),
    EnvVar("EDA_AGENT_COMPUTE", "Server and tool surface", "python",
           "`python`, `rust` or `auto`: which implementation runs the "
           "CPU-heavy loops. See [Rust compute](RUST_COMPUTE.md). Same as "
           "`--compute`."),
    EnvVar("EDA_AGENT_ROUTE_KERNEL", "Server and tool surface", "compiled",
           "`python` keeps the board router's path search in Python "
           "(scipy) even when the compiled `eda-agent[route]` kernel is "
           "installed."),
    EnvVar("EDA_AGENT_ROUTER", "Server and tool surface",
           "the profile's `router.json`, else `default`",
           "Which autorouter engine routing runs use: `default`, or `euan` "
           "for the alternative router from Euan's fork (off unless set). "
           "Overrules `eda-agent router-use`."),
    EnvVar("EDA_AGENT_REMINDER_EVERY", "Server and tool surface", "10",
           "How often `app_ping` / `app_attach` repeat the datasheet-first "
           "reminder: on the first call, then every Nth. `1` sends it every "
           "time."),
    EnvVar("EDA_AGENT_HEADLESS_REVIEW", "Server and tool surface", "off",
           "`1` enables the offline review, BOM and netlist commands and "
           "tools that read `.SchDoc`/`.PrjPcb` files with no Altium "
           "running. Same as `--offline` on those commands."),
    # ---- Workspace and Altium bridge ------------------------------------
    EnvVar("EDA_AGENT_WORKSPACE", "Workspace and Altium bridge",
           r"`%USERPROFILE%\EDA Agent\workspace`",
           "The folder Python and the Altium script exchange request and "
           "response files through. Must agree on both sides; "
           "`eda-agent health` checks it."),
    EnvVar("EDA_AGENT_POINTER_FILE", "Workspace and Altium bridge",
           r"`C:\ProgramData\eda-agent\workspace-path.txt`",
           "Where Python writes the resolved workspace path for the Altium "
           "script to read (DelphiScript cannot read environment variables). "
           "Mainly for tests."),
    EnvVar("EDA_AGENT_EDIT_BACKUP_DIR", "Workspace and Altium bridge",
           "the `dir` of `~/.eda-agent/edit_backup.json`, else "
           "`<workspace>/edit_backups`",
           "Folder for the copies of unsaved library edits "
           "(`eda-agent edit-backup`). Overrides the settings file."),
    EnvVar("EDA_AGENT_ALTIUM_SCRIPT_PROJECT", "Workspace and Altium bridge",
           "off",
           "Full path of the installed `Altium_API.PrjScr`. When set, the "
           "first design command starts the polling loop in the open Altium "
           "if it is not running."),
    EnvVar("EDA_AGENT_ALTIUM_PROCESS", "Workspace and Altium bridge",
           "`X2.exe`, then `DXP.exe`",
           "The Altium process name `doctor` and the bridge look for, if "
           "yours differs."),
    EnvVar("EDA_AGENT_ALTIUM_DIR", "Workspace and Altium bridge",
           "found from the registry",
           "Altium's install folder, used to read its translated menu and "
           "dialog captions. Set it to aim at a second Altium version."),
    EnvVar("EDA_AGENT_KEEP_BOARD_IN_VIEW", "Workspace and Altium bridge", "off",
           "`1` fits the board or sheet in view after each edit, at most "
           "every two seconds. Same as Keep board in view on the Config tab; "
           "either one turns it on."),
    # ---- Safety ---------------------------------------------------------
    EnvVar("EDA_AGENT_READONLY", "Safety and what the AI may do", "off",
           "`1` refuses every command that is not a read. The stricter of "
           "this and the Config tab's Edits switch wins."),
    EnvVar("EDA_AGENT_UI_AUTOMATION", "Safety and what the AI may do", "on",
           "`0` (or `false`, `no`, `off`) refuses every synthesised "
           "keystroke, click and menu pick. Reading dialogs stays on. Read "
           "on every event, so it takes effect at once."),
    # ---- Web dashboard --------------------------------------------------
    EnvVar("EDA_AGENT_NO_DASHBOARD", "Web dashboard", "off",
           "`1` starts the MCP server without the web dashboard. Same as "
           "`--no-dashboard`."),
    EnvVar("EDA_AGENT_DISABLE_DASHBOARD", "Web dashboard", "off",
           "Alias of `EDA_AGENT_NO_DASHBOARD`."),
    EnvVar("EDA_AGENT_HEADLESS", "Web dashboard", "off",
           "Alias of `EDA_AGENT_NO_DASHBOARD`. Same as `--headless`."),
    # ---- Logs and token usage -------------------------------------------
    EnvVar("EDA_AGENT_LOG_DIR", "Logs and token usage",
           r"`%USERPROFILE%\EDA Agent\logs`",
           "Folder of the rotating, secret-redacting server log."),
    EnvVar("EDA_AGENT_REPLY_DIR", "Logs and token usage", "off",
           "A folder that keeps every bridge reply whole, one JSON file per "
           "call with its command and parameters, for debugging. The files "
           "hold design data and are never cleared."),
    EnvVar("EDA_AGENT_LOG_MAX_MB", "Logs and token usage", "10",
           "Rotate a log file at this size."),
    EnvVar("EDA_AGENT_LOG_BACKUPS", "Logs and token usage", "5",
           "Rotated log files kept."),
    EnvVar("EDA_AGENT_LOG_TOTAL_MAX_MB", "Logs and token usage", "200",
           "Hard cap for the whole log folder. The oldest rotated files go "
           "first."),
    EnvVar("EDA_AGENT_LOG_MIN_FREE_MB", "Logs and token usage", "1024",
           "Below this much free disk, DEBUG and INFO logging stop and one "
           "CRITICAL line says why."),
    EnvVar("EDA_AGENT_USAGE_OFF", "Logs and token usage", "off",
           "`1` stops counting the tokens each tool call costs. Same as "
           "`usage_stats: off` in preferences. See "
           "[Token usage](TOKEN_USAGE.md)."),
    EnvVar("EDA_AGENT_USAGE_DIR", "Logs and token usage",
           "the design workspace",
           "Where the token usage files are kept."),
    # ---- Profiles, policies, modes --------------------------------------
    EnvVar("EDA_AGENT_PROFILE_DIR", "Profiles, policies and design modes",
           "unset",
           "A profile folder to use, ahead of a project-local "
           "`.eda-agent/profile/` and the central `profile-use` choice. "
           "See [Profiles](PROFILES.md)."),
    EnvVar("EDA_AGENT_PHASES", "Profiles, policies and design modes",
           "the profile's `phase_gates.json`, else none",
           "NPI stages to run, comma-separated (`evt,dvt,pvt`), `all`, or "
           "`none`. Overrules the profile. Same as `--phases`."),
    EnvVar("EDA_AGENT_MODE", "Profiles, policies and design modes",
           "the profile's `default_mode`, else `full_design`",
           "The design mode a run uses when it names none. Same as "
           "`--mode`. See [Design modes](DESIGN_MODES.md)."),
    EnvVar("EDA_AGENT_POLICY_DIR", "Profiles, policies and design modes",
           "unset (nothing imposed)",
           "Folder of company policy files: `naming.json` for "
           "`lib_check_naming` / `lib_make_name`, and `rules/*.json` for "
           "`design_check_company_rules`."),
    EnvVar("EDA_AGENT_IPC_DIR", "Profiles, policies and design modes",
           "the bundled data",
           "Folder with your own `ipc7351b_goals.json`, `company_goals.json` "
           "and `naming.json` for the IPC-7351 footprint tools. "
           "`ALTIUM_AI_IPC_DIR` is read as an older name for it."),
    # ---- Altium 365 -----------------------------------------------------
    EnvVar("EDA_AGENT_NEXAR_APP_ID", "Altium 365 and Nexar", "unset",
           "Your Nexar app's client id. Turns on the Nexar route; sign in "
           "once with `eda-agent altium365-login`. With the secret below it "
           "also serves the `nexar` part search when `NEXAR_CLIENT_ID` is "
           "unset."),
    EnvVar("EDA_AGENT_NEXAR_CLIENT_SECRET", "Altium 365 and Nexar", "unset",
           "The client secret of an app made in the Nexar portal. Sent only "
           "to Nexar's token endpoint. Set it with `setx`, never in a chat. "
           "The `nexar` part search uses it with the app id above when "
           "`NEXAR_CLIENT_SECRET` is unset."),
    EnvVar("EDA_AGENT_NEXAR_REDIRECT", "Altium 365 and Nexar",
           "`http://localhost:3000/login`",
           "The redirect URL registered on your Nexar app, if it differs."),
    EnvVar("EDA_AGENT_ALTIUM365_DOMAIN", "Altium 365 and Nexar", "unset",
           "Your workspace host, for the direct route to the workspace's "
           "own API. Wins over Nexar when set."),
    EnvVar("EDA_AGENT_ALTIUM365_TOKEN", "Altium 365 and Nexar", "unset",
           "A workspace API token for the direct route (only plans whose "
           "admin pages offer API tokens)."),
    EnvVar("EDA_AGENT_ALTIUM365_WORKSPACES", "Altium 365 and Nexar",
           "every workspace the account reaches",
           "Comma-separated workspace URLs the `altium365_` tools may act "
           "on. `eda-agent start` sets it from `workspace.json`."),
    EnvVar("EDA_AGENT_ALTIUM365_TIMEOUT_S", "Altium 365 and Nexar", "60",
           "Seconds each Altium 365 request may take."),
    EnvVar("EDA_AGENT_ALTIUM_MCP", "Workspace and Altium bridge", "auto",
           "`off` stops eda-agent using Altium's own MCP server (the AD 26.5+ "
           "MCP Server extension) even when its connectors are configured. "
           "See [Altium's MCP server](ALTIUM_MCP.md)."),
    EnvVar("EDA_AGENT_ALTIUM_MCP_CONFIG", "Workspace and Altium bridge",
           "unset",
           "A JSON file with Altium's MCP connector entries (for example the "
           "block copied from Preferences > Data Management > MCP Server). "
           "Read before the AI clients' own configuration files."),
    EnvVar("EDA_AGENT_ALTIUM_MCP_INSTANCE", "Workspace and Altium bridge",
           "unset",
           "Pin eda-agent to one Altium instance: passed to Altium's bridge "
           "as `--instance-id`."),
    EnvVar("EDA_AGENT_ALTIUM_MCP_TIMEOUT_S", "Workspace and Altium bridge",
           "120", "Seconds one call to Altium's MCP server may take."),
    EnvVar("EDA_AGENT_ALTIUM_MCP_IDLE_S", "Workspace and Altium bridge",
           "600", "Seconds a session to Altium's MCP server stays open with "
                  "no request before eda-agent closes it."),
    # ---- Parts and libraries --------------------------------------------
    EnvVar("EDA_AGENT_PART_PROVIDERS", "Parts, libraries and datasheets",
           "none",
           "Comma-separated part providers to enable for `part_search` and "
           "`part_fetch`. See [Part sourcing](PART_SOURCING.md)."),
    EnvVar("EDA_AGENT_CACHE_DIR", "Parts, libraries and datasheets",
           r"`%LOCALAPPDATA%\eda-agent\parts-cache`",
           "Where provider indexes and cached datasheets are kept."),
    EnvVar("EDA_AGENT_DATASHEET_HOSTS", "Parts, libraries and datasheets",
           "none (deny by default)",
           "Comma-separated hosts `part_cache_datasheet` may download from."),
    EnvVar("EDA_AGENT_DOCS_ROOT", "Parts, libraries and datasheets",
           "the nearest `.eda` folder above the current directory",
           "Design workspace (or its `.eda` folder) that `part_fetch_docs` "
           "keeps documents in when no workspace is passed."),
    EnvVar("EDA_AGENT_DESIGN_WORKSPACE", "Parts, libraries and datasheets",
           "`EDA_AGENT_DOCS_ROOT`, else the nearest folder with `.eda-agent` or "
           "`.eda` above the current directory",
           "Design workspace whose client rules the library rule gate "
           "(`lib_get_rules`) loads and whose `.eda/rules-gate.json` it keeps."),
    EnvVar("EDA_AGENT_RULE_GATE", "Parts, libraries and datasheets",
           "on",
           "`off` only in the test suite. The gate refuses library edits until "
           "the rules are loaded; people never switch it off."),
    EnvVar("EDA_AGENT_SKILLS_DIR", "Parts, libraries and datasheets",
           "this checkout's `skills` folder",
           "Folder of the generic skills (`SKILL.md`, `rules.yaml`, "
           "`categories.yaml`) that `eda-agent skills` reads."),
    EnvVar("EDA_AGENT_BROWSER_PROFILE", "Parts, libraries and datasheets",
           "`<workspace>/.eda/browser-profile`",
           "Profile folder of the browser `part_fetch_docs` opens for sites "
           "that refuse plain HTTP. Never the person's own profile."),
    EnvVar("EDA_AGENT_DOWNLOADS_DIR", "Parts, libraries and datasheets",
           "the Windows Downloads folder (`~/Downloads` elsewhere)",
           "Folder `part_ul_pickup` looks in for the Ultra Librarian ZIP "
           "the person downloaded."),
    EnvVar("EDA_AGENT_BROWSER", "Parts, libraries and datasheets",
           "Edge, then Chrome or Chromium on PATH",
           "Browser executable `part_fetch_docs` drives."),
    EnvVar("EDA_AGENT_ALTIUM_LIBRARIES", "Parts, libraries and datasheets",
           r"`%PUBLIC%\Documents\Altium\Library` and the Library and Projects folders under `%USERPROFILE%\Documents\Altium`",
           "Folders the `altium_local` provider searches, separated by `;` "
           "on Windows."),
    EnvVar("EDA_AGENT_KICAD_SYMBOL_DIR", "Parts, libraries and datasheets",
           "`KICAD_SYMBOL_DIR`, then the KiCad install",
           "KiCad symbol libraries for the `kicad_local` provider."),
    EnvVar("EDA_AGENT_KICAD_FOOTPRINT_DIR", "Parts, libraries and datasheets",
           "`KICAD_FOOTPRINT_DIR`, then the KiCad install",
           "KiCad footprint libraries for the `kicad_local` provider."),
    EnvVar("EDA_AGENT_KICAD_3DMODEL_DIR", "Parts, libraries and datasheets",
           "`KICAD_3DMODEL_DIR`, then the KiCad install",
           "KiCad 3D models for the `kicad_local` provider."),
    # ---- Simulation -----------------------------------------------------
    EnvVar("EDA_AGENT_LTSPICE_EXE", "Simulation", "found on the machine",
           "Path to the LTspice executable."),
    EnvVar("EDA_AGENT_LTSPICE_RUNS", "Simulation",
           r"`%USERPROFILE%\EDA Agent\ltspice`",
           "Where each LTspice run gets its own folder."),
    EnvVar("EDA_AGENT_LTSPICE_MODEL_ROOTS", "Simulation", "none",
           "Extra folders of LTspice models a deck may include, separated "
           "by `;` on Windows."),
    EnvVar("EDA_AGENT_SPICE_MODEL_DIRS", "Simulation", "none",
           "Extra folders of SPICE models `design_simulate_deck` may "
           "include, separated by `;` on Windows."),
    EnvVar("EDA_AGENT_EM_RUNS", "Simulation", r"`%USERPROFILE%\EDA Agent\em`",
           "Where each openEMS field-solver run (`sim_em_build_model`) gets "
           "its own folder. Runs can be large: point it at a drive with room."),
    EnvVar("EDA_AGENT_THERMAL_RUNS", "Simulation", r"`%USERPROFILE%\EDA Agent\thermal`",
           "Where each `sim_thermal_analysis` run writes its heat maps, fields "
           "and report, one folder per run."),
    EnvVar("EDA_AGENT_PDN_RUNS", "Simulation", r"`%USERPROFILE%\EDA Agent\pdn`",
           "Where `sim_pdn_ir_drop` and `sim_pdn_impedance` write their maps, "
           "curves and SPICE decks, one folder per run."),
    EnvVar("EDA_AGENT_SIM_JOBS", "Simulation", r"`%USERPROFILE%\EDA Agent\jobs`",
           "Where simulation jobs (`sim_job_run`, the dashboard's Simulation "
           "page) keep their folders: one per problem, one subfolder per engine."),
    EnvVar("EDA_AGENT_ENGINES_DIR", "Simulation", r"`%USERPROFILE%\EDA Agent\engines`",
           "Where `eda-agent install-deps` puts what it builds or installs "
           "apart from eda-agent: engines in their own Python environment, "
           "and programs built with Rust (pcb-toolkit). Install logs go "
           "beside it."),
    EnvVar("EDA_AGENT_FEATURES_FILE", "Simulation", r"`%USERPROFILE%\.eda-agent\features.json`",
           "The choices made on the dashboard's Features page and with "
           "`eda-agent features`: switchable features turned off or on "
           "(`--off`, `--on`), and saved program locations (`--set-path`), "
           "which apply to every later session unless the environment sets "
           "the same variable."),
    EnvVar("EDA_AGENT_NGSPICE", "Simulation",
           r"`ngspice_con` or `ngspice` on `PATH`, then Homebrew's "
           r"`/opt/homebrew/bin` or `/usr/local/bin` (macOS), then `C:\Spice64\bin`",
           "The ngspice console program, or the folder it was unzipped to."),
    EnvVar("EDA_AGENT_OPENEMS_DIR", "Simulation", "none",
           "The unzipped openEMS folder (Windows build). Added to `PATH` for "
           "the solver run, so the bindings find their DLLs."),
    EnvVar("EDA_AGENT_OPENEMS_PYTHON", "Simulation", "this Python, then `python` on PATH",
           "A Python that can `import openEMS`, used to run the solver."),
    EnvVar("EDA_AGENT_OPENEMS_ENGINE", "Simulation", "openEMS's own default",
           "The engine openEMS solves with: `gpu`, `cpu` (both need a version "
           "after 0.37.0), `multithreaded` or `basic`. When openEMS has no such "
           "engine, or no usable graphics card, its default runs and the "
           "results say so."),
    EnvVar("EDA_AGENT_HERTZON_CLI", "Simulation",
           r"`hertzon-cli` on `PATH`, then `%LOCALAPPDATA%\Programs\Hertzon`, "
           "then `~/.local/share/hertzon`",
           "Hertzon's command line (`hertzon-cli`), or a Hertzon folder that "
           "holds it (directly or in `.venv`), for the `hertzon` simulation "
           "engine and `sim_hertzon_solve`."),
    EnvVar("EDA_AGENT_FYPA", "Simulation", "`FYPA` on `PATH`",
           "The FYPA folder (a source checkout with its `.venv`) or its program, for the "
           "`fypa` engine: a second opinion on a supply rail's DC drop."),
    EnvVar("EDA_AGENT_FYTA", "Simulation", "`FYTA` on `PATH`",
           "The FYTA folder (a source checkout with its `.venv`), for the `fyta` engine: "
           "a second opinion on the board's temperature."),
    EnvVar("EDA_AGENT_ALTIUM_CRUNCHER", "3D models and Altium SDK",
           "`altium-cruncher` or `acr` on `PATH`",
           "The altium-cruncher program (the command line of altium_monkey) or the folder "
           "that holds it, for `proj_export_offline`."),
    # ---- 3D and SDK -----------------------------------------------------
    EnvVar("EDA_AGENT_STEP_WRITER", "3D models and Altium SDK", "cadquery",
           "`freecad` tries FreeCAD before CadQuery when building a STEP "
           "model. With neither, the body is extruded and the reply says so."),
    EnvVar("EDA_AGENT_SDK_JSON", "3D models and Altium SDK",
           "`reference/altium_sdk.json`",
           "The reflected Altium SDK that `sdk-coverage` reads."),
    EnvVar("EDA_AGENT_SDK_SYMBOLS", "3D models and Altium SDK",
           "Altium's scripting engine library",
           "The scripting DLL `sdk-symbols` reads its symbol table from."),
    EnvVar("EDA_AGENT_PCB_TOOLKIT", "3D models and Altium SDK",
           "`pcb-toolkit` on `PATH`, then the one `eda-agent install-deps` built",
           "Path to a pcb-toolkit binary for `calc-cross-check` and "
           "`pcb_calc_cross_check`."),
    EnvVar("EDA_AGENT_FREECADCMD", "3D models and Altium SDK",
           "`freecadcmd` on `PATH`, then FreeCAD's install folders",
           "FreeCAD's headless `freecadcmd`, used for STEP models when "
           "CadQuery is not installed."),
    # ---- KiCad and EasyEDA ----------------------------------------------
    EnvVar("EDA_AGENT_KICAD_CLI", "KiCad and EasyEDA Pro",
           r"`kicad-cli` on `PATH`, then the newest `Program Files\KiCad` "
           "(Windows), `KiCad.app` in `/Applications` or `~/Applications` "
           "(macOS) or `/usr/bin/kicad-cli` (Linux)",
           "KiCad's `kicad-cli`, used for the Altium to KiCad conversion and "
           "the KiCad exports."),
    EnvVar("EDA_AGENT_EASYEDA_HOST", "KiCad and EasyEDA Pro", "127.0.0.1",
           "Address the server listens on for the EasyEDA Pro extension."),
    EnvVar("EDA_AGENT_EASYEDA_PORT", "KiCad and EasyEDA Pro", "8787",
           "Port the server listens on for the EasyEDA Pro extension."),
    EnvVar("EDA_AGENT_EASYEDA_VERIFIED", "KiCad and EasyEDA Pro",
           "next to the extension build",
           "The file that records which EasyEDA tools were verified live."),
    EnvVar("EDA_AGENT_DBLIB_DIRECT", "Parts, libraries and datasheets", "1",
           "`0` sends every DbLib search and record lookup to Altium instead "
           "of reading the database directly from Python over ADO (Windows)."),
    # ---- Updates and development ----------------------------------------
    EnvVar("EDA_AGENT_SCRIPTS_DIR", "Updates and development",
           "the folder Altium loads the scripts from",
           "The one folder `install-scripts` and `update` deploy the Altium "
           "scripts to, in place of every folder Altium registers."),
    EnvVar("EDA_AGENT_UPDATE_CHECK", "Updates and development", "1",
           "`0` stops the hourly background check for new commits from "
           "reaching the network."),
    EnvVar("EDA_AGENT_ASSUME_YES", "Updates and development", "off",
           "`1` answers yes to overwrite prompts in the CLI, like `--force`."),
    EnvVar("EDA_AGENT_RELOAD", "Updates and development", "off",
           "`1` runs the server behind a reloading proxy, so Python edits "
           "take effect without reconnecting the client."),
)

#: Names that look like settings in the source and are not. Each says what
#: it is, so the list cannot quietly absorb a real setting.
NOT_SETTINGS: dict[str, str] = {
    "EDA_AGENT_HOLD": "a placeholder footprint name in the Pascal library code",
    "EDA_AGENT_HOLD_": "the prefix of numbered placeholder footprint names in "
                       "the Pascal library code",
    "EDA_AGENT_SESSION": "internal: the session tag a server sets for the "
                         "processes it starts, not a setting",
    "EDA_AGENT_BACKEND_REEXEC": "internal: `_EDA_AGENT_BACKEND_REEXEC` marks "
                                "the re-exec that applies `--backend`",
}

#: Variables the code reads that are not eda-agent's own names.
OTHER_ENV_VARS: tuple[EnvVar, ...] = (
    EnvVar("ALTIUM_AI_IPC_DIR", "Profiles, policies and design modes", "unset",
           "Older name for `EDA_AGENT_IPC_DIR`, still read."),
    EnvVar("KICAD_SYMBOL_DIR", "Parts, libraries and datasheets", "KiCad's own",
           "KiCad's standard variable, used when the `EDA_AGENT_` one is unset."),
    EnvVar("KICAD_FOOTPRINT_DIR", "Parts, libraries and datasheets", "KiCad's own",
           "KiCad's standard variable, used when the `EDA_AGENT_` one is unset."),
    EnvVar("KICAD_3DMODEL_DIR", "Parts, libraries and datasheets", "KiCad's own",
           "KiCad's standard variable, used when the `EDA_AGENT_` one is unset."),
)

#: The Config tab / preferences.json keys (eda_agent.preferences.CHOICES).
PREFERENCES: dict[str, str] = {
    "value_format": "How a component value is written when it is cleaned up: "
                    "`none` leaves it as written, `rkm` gives 4K7 / 2u2, "
                    "`si` gives 4.7k / 2.2u.",
    "value_unit": "Under `si`, `with` adds the unit (100nF, 3.3V; never on "
                  "resistors). Always `without` under `rkm`.",
    "edits": "`readonly` refuses every command that is not a read. Safety "
             "switch: the stricter setting wins.",
    "deleting": "`refused` turns away commands that delete or remove. Safety "
                "switch.",
    "closing": "`refused` turns away commands that close a document or "
               "project. Safety switch.",
    "ui_automation": "`off` refuses menus, dialogs and keystrokes. Safety "
                     "switch.",
    "keep_in_view": "`on` fits the board or sheet in view after each edit.",
    "dialogs": "`manual` leaves dialogs such as the change order for you to "
               "answer, instead of the tool answering them.",
    "usage_stats": "`off` stops counting the tokens each tool call costs.",
    "routing": "Routing discipline. `enforced` (default) routes only the "
               "nets the AI has decided in the routing brief, and waits for "
               "every finding to be answered; `advisory` routes and reports "
               "them without waiting; `off` asks for no brief.",
    "basic_3d_models": "`allowed` lets a footprint keep a basic 3D model "
                       "(extruded boxes, cylinders or spheres, no STEP). "
                       "Under `not_allowed` (default) such footprints are "
                       "reported and the AI asks before replacing them.",
    "altium_autorouter": "`allowed` lets the AI start Altium's own "
                         "autorouter. Under `not_allowed` (default) it routes "
                         "with eda-agent's router.",
    "length_units": "The unit a new AI session gives and reads lengths in: "
                    "`mil` (default) or `mm`. Each session may change its "
                    "own with the `length_units` tool.",
    "theme": "The web dashboard's look: `system`, `light` or `dark`. Set in "
             "the profile only; the Altium panel has no switch for it.",
}

#: <workspace>/.eda-agent/workspace.json keys (eda_agent.workspace_start.KEYS).
WORKSPACE_KEYS: dict[str, str] = {
    "profile": "The owner profile `eda-agent start` activates for this "
               "workspace.",
    "dashboard_port": "The web dashboard's port for this workspace "
                      "(0 = the default).",
    "altium365_workspaces": "Altium 365 workspace URLs (https://) the "
                            "`altium365_` tools may act on here. Exported "
                            "as `EDA_AGENT_ALTIUM365_WORKSPACES`.",
}

#: Keys of profile files that the code checks key by key.
PROFILE_KEYS: dict[str, dict[str, str]] = {
    "footprint_defaults.json": {
        "pad_corner_radius_pct": "Pad corner rounding in percent (0 to "
                                 "100) used when a footprint tool is given "
                                 "none.",
    },
    "document_settings.json": {
        "schematic_units": "Units for new schematic documents.",
        "pcb_units": "Units for new boards (documentation only for a board; "
                     "a footprint library follows them when it has none of "
                     "its own).",
        "schematic_snap_grid_mil": "Schematic snap grid, in mils.",
        "schematic_visible_grid_mil": "Schematic visible grid, in mils.",
        "symbol_units": "Units `lib_open_library` sets on a symbol library "
                        "(default: `schematic_units`).",
        "symbol_snap_grid_mil": "Its snap grid, in mils (default: the "
                                "schematic's).",
        "symbol_visible_grid_mil": "Its visible grid, in mils (default: the "
                                   "schematic's).",
        "symbol_show_hidden_pins": "Whether it shows hidden pins.",
        "symbol_show_comment_designator": "Whether it shows Comment and "
                                          "Designator; no script can set it, so "
                                          "it is listed to be ticked by hand.",
        "footprint_units": "Units `lib_open_library` sets on a footprint "
                           "library, `mm` or `mil` (default: `pcb_units`).",
        "footprint_snap_grid_mm": "Its Global Board Snap Grid step, in mm.",
        "footprint_snap_distance_mm": "Its Snap Distance, in mm; listed to be "
                                      "set by hand.",
        "footprint_axis_snap_range_mm": "Its Axis Snap Range, in mm; listed "
                                        "to be set by hand.",
    },
    "phase_gates.json": {
        "stages": "The NPI stages this owner runs, e.g. `[\"evt\", \"dvt\", "
                  "\"pvt\"]`. Absent means none.",
    },
}
