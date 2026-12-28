# macOS (KiCad)

eda-agent runs on a Mac with the KiCad backend. Altium Designer exists
only for Windows, so on macOS the server drives KiCad: the open board
through KiCad's API, and schematics, exports and checks through
`kicad-cli`.

Back to the [README](../README.md) · [EDA backends](BACKENDS.md)

## What you need

- macOS 12 or later, Intel or Apple silicon
- Python 3.11 or later (`brew install python@3.12`, or python.org)
- KiCad 9 or later (`brew install --cask kicad`, or the disk image from
  [kicad.org](https://www.kicad.org/download/macos/))
- Optional: ngspice for `kicad_run_spice` (`brew install ngspice`)

## 1. Install

```bash
git clone https://github.com/MOREmbedded/eda-agent
cd eda-agent
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

Optional extras (plots, STEP models, Rust kernels) install the same way
as on Windows: `.venv/bin/eda-agent install-deps --all`.

## 2. Turn on KiCad's API

In KiCad: **Preferences -> Plugins -> Enable KiCad API**, then restart
KiCad and open your board in the PCB editor. KiCad then listens on
`/tmp/kicad/api.sock`.

## 3. Connect your AI

Use the full path of `eda-agent`. A server started by a Mac app gets a
short `PATH` that does not contain your virtual environment or
Homebrew.

Claude Code:

```bash
claude mcp add -s user kicad -e EDA_AGENT_BACKEND=kicad -- "$PWD/.venv/bin/eda-agent"
```

Claude Desktop: edit
`~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "kicad": {
      "command": "/Users/<you>/eda-agent/.venv/bin/eda-agent",
      "env": { "EDA_AGENT_BACKEND": "kicad" }
    }
  }
}
```

Any other MCP client: a local **stdio** server that runs that path with
`EDA_AGENT_BACKEND=kicad`.

## 4. Check it

Ask your AI to run `kicad_ping`. It answers with KiCad's version and the
socket. `.venv/bin/eda-agent features` lists what was found.

## Where eda-agent looks

Newest version first when several are installed:

| What | Where |
| --- | --- |
| `kicad-cli` | `PATH`, then `KiCad.app/Contents/MacOS/kicad-cli` in `/Applications/KiCad`, `/Applications` or `~/Applications` |
| KiCad's Python (with `pcbnew`) | `KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3` |
| Shipped symbols, footprints, 3D models | `KiCad.app/Contents/SharedSupport` |
| API socket | `/tmp/kicad/api.sock` (not `$TMPDIR`) |
| `ngspice` | `PATH`, then `/opt/homebrew/bin`, `/usr/local/bin`, `/opt/local/bin` |

The version of each `KiCad.app` is read from its `Info.plist`, so a
"KiCad 10" folder beside "KiCad" is ranked correctly.

Overrides, for an install somewhere else:

| Variable | Points at |
| --- | --- |
| `EDA_AGENT_KICAD_CLI` | a `kicad-cli` |
| `KICAD_API_SOCKET` | KiCad's API socket (`ipc://` prefix allowed) |
| `EDA_AGENT_KICAD_SYMBOL_DIR`, `EDA_AGENT_KICAD_FOOTPRINT_DIR`, `EDA_AGENT_KICAD_3DMODEL_DIR` | the shipped libraries |
| `EDA_AGENT_NGSPICE` | an `ngspice` program |

All settings are in [All options](OPTIONS.md).

## What does not work on macOS

- Everything that needs Altium Designer: the `altium` backend, the
  Altium scripts, Altium 365 item editing, and the Altium to KiCad
  conversion (`proj_convert_to_kicad`), which reads the project through
  Altium.
- Windows-only helpers: screen capture of Altium windows and the Altium
  status panel.
- KiCad's own simulator library (`libngspice` in the bundle) is not a
  program eda-agent can run; install standalone ngspice for
  `kicad_run_spice`.

## Troubleshooting

- **"cannot reach KiCad's API server at /tmp/kicad/api.sock"**: KiCad is
  closed, the API is off (step 2), or no board is open in the PCB editor.
- **kicad-cli not found**: KiCad is outside `/Applications` and
  `~/Applications`; set `EDA_AGENT_KICAD_CLI`.
- **`import pcbnew` fails** in a converter step: check that
  `KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 -c "import pcbnew"`
  works. Never `pip install` into that Python without `--user`; it breaks
  the app's signature.
- **The server does not start from Claude Desktop**: the `command` must
  be the full path to `eda-agent` (step 3).

Linux works the same way, with `/usr/bin/kicad-cli`, the system
`python3`, `/usr/share/kicad`, and the Flathub KiCad's socket under
`~/.var/app/org.kicad.KiCad`.
