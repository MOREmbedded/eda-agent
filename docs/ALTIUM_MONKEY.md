# Exports without Altium (altium_monkey)

[altium_monkey](https://github.com/wavenumber-eng/altium_monkey) is an
independent reader of Altium files. Its command line, `altium-cruncher`
(`acr` for short), turns a saved project into a review bundle, a BOM, a
placement list, a netlist, drawings, Gerber files or an IPC-2581 package,
with Altium closed. `proj_export_offline` runs it.

## When to use it

- The project is not open, or Altium is busy or on another computer.
- You want a quick overview of an unfamiliar design: the `review` export
  puts parts, nets, supply rails, notes, drawings and rules in one folder.
- You want to hold Altium's own BOM, netlist or Gerber files against a
  reading that shares no code with Altium.

For an open design use the tools that ask Altium. This one reads the file
as last saved, so an edit you have not saved is not in the result. The
reply gives the time of the newest file it read (`saved`). Boards are
ordered from Altium's output.

## Install

```bash
uv tool install altium-cruncher
eda-agent features --deep
```

It needs Python 3.12 or later, which `uv` brings along. eda-agent finds
`altium-cruncher` or `acr` on `PATH`. When it is somewhere else:

```bash
eda-agent features --set-path EDA_AGENT_ALTIUM_CRUNCHER=D:\Tools\altium-cruncher
```

`eda-agent features --off altium-monkey` switches it off.

## The exports

| `what` | Reads | Gives |
|---|---|---|
| `review` | `.PrjPcb`, `.SchDoc`, `.PrjMbd` | A review bundle. Start with `review_summary.json`; `bom.csv`, `notes.json`, `compilation.json`, `schematics/` and `pcb/` sit beside it |
| `bom` | `.PrjPcb`, `.SchDoc` | The BOM as `csv`, `json`, `xlsx`, `grouped-csv`, `grouped-xlsx`, `jlc-csv` or `jlc-xlsx` |
| `pick-place` | `.PrjPcb` | Placement as `csv`, `json`, `xlsx`, `jlc-cpl` or `jlc-cpl-xlsx` |
| `connectivity` | `.PrjPcb`, `.SchDoc`, `.PrjMbd` | The compiled nets and pins, `connectivity.json` |
| `notes` | `.PrjPcb`, `.SchDoc` | Notes and free text on the sheets |
| `schematic-svg` | `.PrjPcb`, `.SchDoc`, `.SchLib` | One drawing per sheet or symbol |
| `board-svg` | `.PrjPcb`, `.PcbDoc` | One drawing per board layer |
| `board-picture` | `.PrjPcb`, `.PcbDoc` | A shaded picture of each side with its parts |
| `gerber` | `.PrjPcb`, `.PcbDoc` | Gerber and drill files |
| `ipc2581` | `.PrjPcb`, `.PcbDoc` | An IPC-2581B package |
| `json` | any of the documents, `.SchLib`, `.PcbLib` | Every record as JSON (large) |

```json
proj_export_offline(what="review", source="D:/work/Amp/Amp.PrjPcb")
proj_export_offline(what="bom", source="D:/work/Amp/Amp.PrjPcb",
                    format="grouped-xlsx", variant="Production")
```

On a small four-layer board (31 parts) each export took between 3 and
12 seconds. A long one goes on after the call returns; follow it with
`proj_export_offline_status(folder)`.

Results go to a new folder under the
[simulation jobs folder](SIMULATION.md#jobs), or to `out_dir`, which has to
be new or empty.

## What it does with your files

- eda-agent copies the project's saved documents into the result folder and
  gives altium-cruncher the copy. The program writes settings files beside
  its input, and this keeps them away from your project. The copy is
  removed when the export is done.
- Documents the project names that are missing are listed in `left_out`.
- Only the exports in the table can be run. altium-cruncher can also write
  Altium files, edit projects and drive Altium; eda-agent has no way to ask
  for those. Every change to a design still goes through Altium.
- It works without a network connection, and its drawing cache, which all
  projects share, is switched off.

## License boundary

altium_monkey and altium-cruncher are AGPL-3.0; eda-agent is Apache-2.0.
eda-agent never imports them and contains none of their code. It runs the
program you installed and reads the files it writes, as it does with
openEMS, Hertzon, FYPA and FYTA.

Checked with altium-cruncher 2026.11.26 on Linux.
