# SPDX-License-Identifier: Apache-2.0
"""Engineering tools adapted from the team's Altium AI Automation v3.1.0.

The calculations are offline. Live IPC comparison reads a footprint through
eda-agent's existing, tested Altium bridge.
"""
from __future__ import annotations

import os
import re
from functools import cache, partial
from pathlib import Path
from typing import Any

import anyio

from ..engineering import design_intent, eco_preview, footprint, ipc7351, libcheck, libvalidate, ltspice, ltspice_measure, mapping, naming, pins, rules, symbol
from ..engineering.config import LTspicePolicy
from ..engineering.errors import AltiumAIError
from ..units import MM_PER_MIL


def _result(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        value = fn(*args, **kwargs)
        return {"ok": True, **value} if isinstance(value, dict) else {"ok": True, "result": value}
    except (AltiumAIError, KeyError, TypeError, ValueError, OSError) as exc:
        result: dict[str, Any] = {"ok": False, "reason": str(exc)}
        if isinstance(exc, AltiumAIError) and exc.details:
            result["details"] = exc.details
        return result


def _audit_footprint(footprint: dict, min_pad_gap_um: int, silk_clear_um: int) -> dict:
    return libcheck.summarize(libcheck.audit_footprint(
        footprint, min_pad_gap_um=min_pad_gap_um, silk_clear_um=silk_clear_um))


def _audit_symbol(symbol: dict, grid_mils: int) -> dict:
    return libcheck.summarize(libcheck.audit_symbol(symbol, grid=grid_mils))


def _check_name(kind: str, name: str) -> dict:
    return {"name": naming.NamingPolicy().validate(kind, name)}


def _render_name(kind: str, tokens: dict) -> dict:
    return {"name": naming.NamingPolicy().render(kind, **tokens)}


def _compare_ipc(footprint: dict, spec: dict, tolerance_um: int) -> dict:
    return libcheck.cross_check_ipc(footprint, spec, tol_um=tolerance_um)


def _validate_intent(intent: dict) -> dict:
    return design_intent.validate_intent(intent)


def _parse_pins(csv_text: str, expected_count: int | None) -> dict:
    parsed = pins.parse_pin_table(csv_text)
    return {"pins": pins.pins_to_dicts(parsed),
            "warnings": pins.validate_pins(parsed, expected_count)}


def _generate_symbol(csv_text: str, lib_ref: str, description: str,
                     designator_prefix: str) -> dict:
    parsed = pins.parse_pin_table(csv_text)
    warnings = pins.validate_pins(parsed)
    generated = symbol.generate_symbol(parsed, lib_ref, description, designator_prefix)
    warnings.extend(symbol.check_symbol(generated))
    return {"symbol": generated, "warnings": warnings}


def _validate_ruleset(ruleset: dict) -> dict:
    return rules.validate_ruleset(ruleset)


def _evaluate_rules(ruleset: dict, data: dict) -> dict:
    rules.validate_ruleset(ruleset)
    return rules.evaluate(ruleset, data)


def _validate_library(symbols: dict, footprints: dict, ruleset: dict | None,
                      use_naming: bool) -> dict:
    policy = naming.NamingPolicy() if use_naming else None
    return libvalidate.validate(symbols, footprints, naming=policy, ruleset=ruleset)


def _write_library_validation_report(result: dict, out_dir: str, title: str) -> dict:
    return libvalidate.write_reports(result, Path(out_dir), title)


def _symbol_from_live_details(details: dict) -> dict:
    designator = details.get("designator")
    footprints = [str(m["model_name"]) for m in (details.get("models") or [])
                 if str(m.get("model_type", "")).upper() == "PCBLIB" and m.get("model_name")]
    pins = [{"number": str(p.get("designator", "")), "name": str(p.get("name", "")),
            "x": p.get("x", 0), "y": p.get("y", 0), "length": p.get("length", 0),
            "hidden": bool(p.get("hidden"))}
           for p in (details.get("pins") or [])]
    return {"lib_ref": str(details.get("name", "")),
           "designator": str((designator or {}).get("text", "")) if isinstance(designator, dict) else "",
           "description": str(details.get("description", "")),
           "pin_count": int(details.get("pin_count") or len(pins)),
           "footprints": footprints, "pins": pins,
           "parameters": details.get("parameters") or {}}


def _mils_to_um(value: float) -> int:
    return round(value * MM_PER_MIL * 1000)


def _live_footprint_geometry(raw: dict, overlay_layer: str, courtyard_layer: str) -> dict:
    """Adapt library.get_footprint_pads' response (mils) into libvalidate's
    micrometre shape, isolating silkscreen/courtyard tracks by the layer
    names the caller supplies (Altium has no per-footprint "this is the
    courtyard layer" API; see scripts/altium/Library.pas:Lib_GetFootprintPads).
    courtyard is present only when courtyard_layer matched at least one
    track, so audit_footprint's has_full_geometry stays an honest signal
    rather than a bbox computed from zero tracks."""
    name = str(raw.get("name", ""))
    pads = [
        {"name": str(p["name"]),
         "x": _mils_to_um(p["x"]), "y": _mils_to_um(p["y"]),
         "w": _mils_to_um(p["size_x"]), "h": _mils_to_um(p["size_y"])}
        for p in (raw.get("pads") or [])
    ]
    silkscreen: list[dict] = []
    court_tracks: list[dict] = []
    for prim in (raw.get("primitives") or []):
        if prim.get("kind") != "track" or "x1" not in prim:
            continue
        layer = str(prim.get("layer", ""))
        seg = {"layer": layer,
              "x1": _mils_to_um(prim["x1"]), "y1": _mils_to_um(prim["y1"]),
              "x2": _mils_to_um(prim["x2"]), "y2": _mils_to_um(prim["y2"])}
        if overlay_layer and layer == overlay_layer:
            silkscreen.append(seg)
        if courtyard_layer and layer == courtyard_layer:
            court_tracks.append(seg)
    footprint: dict[str, Any] = {"name": name, "pads": pads, "silkscreen": silkscreen,
                                 "has_3d": bool(raw.get("has_3d"))}
    if court_tracks:
        xs = [v for t in court_tracks for v in (t["x1"], t["x2"])]
        ys = [v for t in court_tracks for v in (t["y1"], t["y2"])]
        footprint["courtyard"] = {"x1": min(xs), "y1": min(ys), "x2": max(xs), "y2": max(ys)}
    if pads:
        footprint["pin1_marker"] = {"present_if_silk": bool(silkscreen)} if silkscreen else None
    return footprint


async def _fetch_live_library(schlib_path: str, pcblib_path: str,
                              max_components: int, max_footprints: int,
                              overlay_layer: str = "", courtyard_layer: str = "") -> tuple[dict, dict, dict]:
    from ..bridge import get_bridge
    bridge = get_bridge()
    meta: dict[str, Any] = {"components_truncated": False, "footprints_truncated": False}

    comp_list = await bridge.send_command_async(
        "library.get_components", {"library_path": schlib_path})
    names = [str(c["name"]) for c in (comp_list.get("components") or [])]
    if len(names) > max_components:
        meta["components_truncated"] = True
        names = names[:max_components]
    symbols = {}
    for name in names:
        details = await bridge.send_command_async(
            "library.get_component_details",
            {"component_name": name, "library_path": schlib_path})
        sym = _symbol_from_live_details(details)
        symbols[sym["lib_ref"] or name] = sym

    fp_list = await bridge.send_command_async(
        "library.get_footprints", {"library_path": pcblib_path})
    fp_names = [str(f["name"]) for f in (fp_list.get("footprints") or [])]
    if len(fp_names) > max_footprints:
        meta["footprints_truncated"] = True
        fp_names = fp_names[:max_footprints]
    footprints = {}
    for name in fp_names:
        raw = await bridge.send_command_async(
            "library.get_footprint_pads",
            {"footprint_name": name, "library_path": pcblib_path})
        fp = _live_footprint_geometry(raw, overlay_layer, courtyard_layer)
        footprints[fp["name"] or name] = fp

    return symbols, footprints, meta


async def _fetch_live_sch_view(project_path: str | None, limit: int) -> tuple[dict, bool]:
    from ..bridge import get_bridge
    bridge = get_bridge()
    params: dict[str, Any] = {"limit": str(limit)}
    if project_path:
        params["project_path"] = project_path
    bom = await bridge.send_command_async("project.get_bom", params)
    comps = bom.get("components") or []
    sch = {
        "components": {str(c["designator"]): str(c.get("footprint") or "") for c in comps},
        "pins": {f"{c['designator']}.{p['pin']}": str(p.get("net") or "")
                for c in comps for p in (c.get("pins") or [])},
    }
    return sch, bool(bom.get("truncated"))


async def _fetch_live_pcb_view(pad_page_limit: int = 5000, max_pages: int = 20) -> dict:
    from ..bridge import get_bridge
    bridge = get_bridge()
    comp_result = await bridge.send_command_async("pcb.get_components", {})
    comps = comp_result.get("components") or []
    pads: list[dict] = []
    offset = 0
    for _ in range(max_pages):
        page = await bridge.send_command_async(
            "pcb.get_pad_properties",
            {"offset": str(offset), "limit": str(pad_page_limit)})
        pads.extend(page.get("pads") or [])
        if not page.get("truncated"):
            break
        offset = page.get("next_offset", offset + pad_page_limit)
    else:
        raise ValueError(
            f"board has more than {max_pages * pad_page_limit} pads; "
            "raise pad_page_limit or max_pages")
    return {
        "components": {str(c["designator"]): str(c.get("footprint") or "") for c in comps},
        "pins": {f"{p['component']}.{p['name']}": str(p.get("net") or "")
                for p in pads if p.get("component")},
    }


def _live_pads_to_um(raw: dict) -> dict:
    if not raw.get("success", True):
        raise ValueError(raw.get("error") or "Altium did not return footprint geometry")
    data = raw.get("data", raw)
    if not isinstance(data, dict) or not isinstance(data.get("pads"), list):
        raise ValueError("Altium response has no pads")
    return {"name": data.get("name", ""), "pads": [
        {"name": str(p["name"]), **{k: round(float(p[f"{k}_mm"]) * 1000)
                                   for k in ("x", "y", "w", "h")}}
        for p in data["pads"]]}


def _ltspice_runner() -> ltspice.LTspiceRunner:
    # One search for every LTspice tool: LTspice 24 (ADI) or XVII (LTC),
    # per-user or system install, or EDA_AGENT_LTSPICE_EXE. This used to
    # look for LTspice 24 only, so a PC with XVII had sim_* find LTspice
    # and eng_ltspice_* report it missing.
    from ..sim.ngspice import find_ltspice
    configured = os.environ.get("EDA_AGENT_LTSPICE_EXE", "")
    if configured and not Path(configured).is_file():
        raise FileNotFoundError(f"EDA_AGENT_LTSPICE_EXE names {configured}, which does not exist")
    found = find_ltspice()
    exe = Path(found) if found else None
    if exe is None:
        raise FileNotFoundError("LTspice not found (LTspice 24 or XVII); set EDA_AGENT_LTSPICE_EXE")
    root = Path(os.environ.get("EDA_AGENT_LTSPICE_RUNS") or Path.home() / "EDA Agent" / "ltspice")
    models = [Path(p) for p in os.environ.get("EDA_AGENT_LTSPICE_MODEL_ROOTS", "").split(os.pathsep) if p]
    # A netlist LTspice writes names its own library by full path.
    from ..sim.model_library import ltspice_library_dirs
    models += sorted({p.parent for p in ltspice_library_dirs()})
    return _runner_for(LTspicePolicy(str(exe), root, model_roots=tuple(models)))


@cache
def _runner_for(policy: LTspicePolicy) -> ltspice.LTspiceRunner:
    """One runner per setup, so its limit on parallel runs holds across calls."""
    return ltspice.LTspiceRunner(policy)


def _project_name(project: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", project):
        raise ValueError("project must be a short name without path separators")
    return project


def _run_ltspice(project: str, timeout_s: float, **what) -> dict:
    return _ltspice_runner().run(_project_name(project), timeout_s=timeout_s, **what)


def _run_ltspice_file(project: str, file: str, timeout_s: float, **what) -> dict:
    source = Path(file)
    if not source.is_absolute():
        raise ValueError("file must be a full path")
    return {"source": str(source),
            **_run_ltspice(project, timeout_s, source_file=source, **what)}


def _ltspice_runs(project: str, run_id: str, limit: int) -> dict:
    if run_id:
        return _ltspice_runner().collect(_project_name(project), run_id)
    return {"runs": _ltspice_runner().list_runs(_project_name(project), max(1, min(limit, 200)))}


def _ltspice_raw(project: str, run_id: str, file: str) -> tuple[Path, Any, list[dict]]:
    """(raw file, its data, the parameters of each step) of a run or a file."""
    if file:
        path = Path(file)
        if not path.is_absolute() or path.suffix.lower() != ".raw":
            raise ValueError("file must be the full path of a .raw file")
        if not path.is_file():
            raise FileNotFoundError(f"no such file: {path}")
        log = path.with_suffix(".log")
        steps = ltspice.parse_log(ltspice.read_text_auto(log))["steps"] if log.is_file() else []
        return path, ltspice.read_raw(path), steps
    if not run_id:
        raise ValueError("give project and run_id, or file")
    runner = _ltspice_runner()
    path, raw = runner.open_raw(_project_name(project), run_id)
    return path, raw, runner.step_values(project, run_id)


def _measure_ltspice(project: str, run_id: str, file: str, traces: list[str],
                     start: float | None, stop: float | None, step: int | None,
                     response: bool, settle_band: float, loop_gain: bool) -> dict:
    if not traces or len(traces) > 40:
        raise ValueError("name 1 to 40 traces or expressions")
    if not 0 < settle_band < 1:
        raise ValueError("settle_band is a fraction, such as 0.02 for 2 %")
    path, raw, params = _ltspice_raw(project, run_id, file)
    out: dict[str, Any] = {"raw_file": str(path), "plot": raw.plotname, "steps": raw.steps}
    if raw.truncated:
        out["truncated"] = "the run stopped early; these numbers cover what was written"
    results = {}
    for name in traces:
        rows = ltspice_measure.measure(raw, name, start, stop, step, settle_band, response,
                                       loop_gain)
        for row in rows:
            if row["step"] <= len(params):
                row["parameters"] = params[row["step"] - 1]
        entry: dict[str, Any] = {"by_step": rows} if raw.steps > 1 else dict(rows[0])
        if len(rows) > 1:
            entry["worst_case"] = ltspice_measure.worst_case(rows)
        entry.pop("step", None)
        results[name] = entry
    return {**out, "results": results}


def _plot_ltspice(project: str, run_id: str, file: str, traces: list[str],
                  start: float | None, stop: float | None, title: str) -> dict:
    from ..engineering import ltspice_plot
    path, raw, params = _ltspice_raw(project, run_id, file)
    if file:
        folder = Path(os.environ.get("EDA_AGENT_LTSPICE_RUNS")
                      or Path.home() / "EDA Agent" / "ltspice") / "plots"
        folder.mkdir(parents=True, exist_ok=True)
    else:
        folder = path.parent
    number = 1
    while (target := folder / f"{path.stem}_plot{number}.png").exists():
        number += 1
    labels = [" ".join(f"{k}={v}" for k, v in p.items()) for p in params]
    return ltspice_plot.draw(raw, traces, target, start, stop, labels, title)


def _export_ltspice(folder: str, deck: str, model_files: list[dict] | None,
                    name: str, overwrite: bool) -> dict:
    """Write a deck and its model files into a folder LTspice can open."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", name):
        raise ValueError("name must be a plain file name without extension")
    target = Path(folder)
    if not target.is_absolute():
        raise ValueError("folder must be a full path")
    deck_path = target / f"{name}.cir"
    if deck_path.exists() and not overwrite:
        raise ValueError(f"{deck_path} exists; pass overwrite=True to replace it")
    text = (deck or "").replace("\r\n", "\n")
    if not text.strip():
        raise ValueError("the deck is empty")
    ltspice.check_netlist(text, target, ())   # .FERRET and escaping paths refused
    target.mkdir(parents=True, exist_ok=True)
    copied = ltspice.copy_model_files(model_files or [], target)
    deck_path.write_text(text, encoding="utf-8")
    return {"deck_file": str(deck_path), "folder": str(target), "model_files": copied,
            "open_with": "LTspice: File > Open, choose the .cir, then Run"}


def _trace_ltspice(project: str, run_id: str, file: str, trace_name: str, step: int,
                   start: float | None, stop: float | None, max_points: int) -> dict:
    if not 2 <= max_points <= 100_000:
        raise ValueError("max_points must be between 2 and 100000")
    path, raw, params = _ltspice_raw(project, run_id, file)
    out = ltspice.trace(raw, trace_name, max_points, step, start, stop)
    if step <= len(params):
        out["parameters"] = params[step - 1]
    return {**out, "plotname": raw.plotname, "steps": raw.steps, "raw_file": str(path)}


async def _off_loop(fn, *args, **kwargs) -> dict[str, Any]:
    """A simulation can take minutes; the server keeps answering meanwhile."""
    return await anyio.to_thread.run_sync(partial(_result, fn, *args, **kwargs))


def register_engineering_tools(mcp, *, altium: bool = False) -> None:
    @mcp.tool()
    def eng_calculate_ipc(spec: dict) -> dict:
        """Calculate an IPC-7351B footprint from package min/max dimensions in mm.

        Requires kind, prefix, density, L, T, W, body_l, body_w, height,
        plus pins and pitch for non-chip packages. Missing solder-joint goals
        are refused; supply company goals via ALTIUM_AI_IPC_DIR.
        """
        return _result(ipc7351.build, spec)

    @mcp.tool()
    def eng_compare_ipc_footprint(footprint: dict, spec: dict,
                                  tolerance_um: int = 20) -> dict:
        """Compare footprint pads in integer micrometres with IPC calculation."""
        return _result(_compare_ipc, footprint, spec, tolerance_um)

    @mcp.tool()
    def eng_audit_footprint(footprint: dict, min_pad_gap_um: int = 150,
                            silk_clear_um: int = 100) -> dict:
        """Audit pads, numbering, courtyard, silkscreen, origin and pin-1 marker.

        Footprint coordinates and dimensions must be integer micrometres.
        """
        return _result(_audit_footprint, footprint, min_pad_gap_um, silk_clear_um)

    @mcp.tool()
    def eng_audit_symbol(symbol: dict, grid_mils: int = 100) -> dict:
        """Audit symbol pin numbers, grid alignment and hidden pins."""
        return _result(_audit_symbol, symbol, grid_mils)

    @mcp.tool()
    def eng_parse_pin_table(csv_text: str, expected_count: int | None = None) -> dict:
        """Parse and validate a datasheet pin CSV: number,name,type[,side]."""
        return _result(_parse_pins, csv_text, expected_count)

    @mcp.tool()
    def eng_generate_symbol(csv_text: str, lib_ref: str, description: str = "",
                            designator_prefix: str = "U") -> dict:
        """Generate schematic symbol geometry on a 100 mil grid from pins."""
        return _result(_generate_symbol, csv_text, lib_ref, description, designator_prefix)

    @mcp.tool()
    def eng_generate_datasheet_footprint(package: dict) -> dict:
        """Build footprint geometry from a datasheet land pattern in mm.

        The package needs footprint_name, body and a dual_row or custom
        pattern. The supplied dimensions are used as printed in the datasheet.
        """
        return _result(footprint.generate_footprint, package)

    @mcp.tool()
    def eng_validate_ruleset(ruleset: dict) -> dict:
        """Validate a JSON engineering ruleset and list required design data."""
        return _result(_validate_ruleset, ruleset)

    @mcp.tool()
    def eng_evaluate_rules(ruleset: dict, data: dict) -> dict:
        """Evaluate owner rules against supplied components, nets and PCB data."""
        return _result(_evaluate_rules, ruleset, data)

    @mcp.tool()
    def eng_parse_ipc_footprint_name(name: str) -> dict:
        """Parse an IPC-7351B footprint name back into package dimensions.

        Returns the kind/pitch/span/pins/density implied by the name, or
        ok: false if the name does not follow a recognised IPC convention.
        """
        parsed = libvalidate.parse_ipc_name(name)
        if parsed is None:
            return {"ok": False, "reason": f"{name!r} does not match a known IPC-7351B naming convention"}
        return {"ok": True, **parsed}

    @mcp.tool()
    def eng_validate_library(symbols: dict, footprints: dict,
                             ruleset: dict | None = None, use_naming: bool = True) -> dict:
        """Audit a whole SchLib/PcbLib pair: checks, IPC-name consistency, footprint links, pin/pad counts.

        Runs per-footprint and per-symbol checks, IPC-name consistency,
        footprint-link resolution, symbol pin vs. footprint pad counts, and
        (with a ruleset) required-parameter checks.

        symbols is lib_ref -> {designator, description, pin_count, footprints,
        pins, parameters}; footprints is name -> {description, pads, ...} as
        produced by footprint.py or by reading an existing PcbLib footprint.
        Phase 1: pass in already-assembled dicts. Reading a whole library
        live from Altium into this shape is Phase 2 work (no bulk library
        dump bridge command exists yet; see docs/ENGINEERING_TOOLS.md).
        """
        return _result(_validate_library, symbols, footprints, ruleset, use_naming)

    @mcp.tool()
    def eng_write_library_validation_report(result: dict, out_dir: str,
                                            title: str = "Library validation") -> dict:
        """Write a library validation result (from eng_validate_library) as CSV and HTML reports."""
        return _result(_write_library_validation_report, result, out_dir, title)

    @mcp.tool()
    def eng_parse_rul(export_text: str) -> dict:
        """Parse a PCB .RUL text export into field records (format varies by AD version)."""
        return _result(lambda: {"records": rules.parse_rul(export_text)})

    @mcp.tool()
    def eng_validate_design_intent(intent: dict) -> dict:
        """Validate requirements, parts and nets in a design-intent document."""
        return _result(_validate_intent, intent)

    @mcp.tool()
    def eng_diff_design_intent(before: dict, after: dict) -> dict:
        """Report components and nets added, removed or changed in design intent."""
        return _result(design_intent.diff_intent, before, after)

    @mcp.tool()
    def eng_eco_preview(sch: dict, pcb: dict) -> dict:
        """Compare a schematic view against a PCB view before running an ECO.

        sch and pcb are both {"components": {designator: footprint},
        "pins": {"designator.pin": net}}. Reports components to
        add/remove, footprint changes, net changes per pin, stray
        PCB-only connections, and whole nets to add/remove - the things
        "Design > Update PCB Document" itself would act on.

        This is a different, coarser check than eng's pad-level ECO
        verification (core.eco_verify.verify_eco, used after an ECO runs
        to catch pads an ECO silently left unbound): this one runs
        BEFORE an ECO and sees component/footprint/net-level changes
        verify_eco cannot. Building sch/pcb from a live schematic/PCB
        read is Phase 2 work; see docs/ENGINEERING_TOOLS.md.
        """
        return _result(eco_preview.diff, sch, pcb)

    @mcp.tool()
    def eng_check_pin_pad_map(pins: list[dict], pads: list[dict],
                              explicit: dict | None = None,
                              unconnected_pads: list[str] | None = None) -> dict:
        """Check that every symbol pin maps to valid footprint pads."""
        return _result(lambda: {"mapping": mapping.build_pin_pad_map(
            pins, pads, explicit, unconnected_pads)})

    @mcp.tool()
    def eng_check_name(kind: str, name: str) -> dict:
        """Check a footprint, symbol or component name against owner policy."""
        return _result(_check_name, kind, name)

    @mcp.tool()
    def eng_render_name(kind: str, tokens: dict) -> dict:
        """Render a footprint, symbol or component name from owner policy."""
        return _result(_render_name, kind, tokens)

    @mcp.tool()
    def eng_scan_delphiscript(source: str) -> dict:
        """Find process, registry and file operations in generated DelphiScript."""
        return _result(lambda: {"findings": libcheck.scan_script(source)})

    @mcp.tool()
    def eng_ltspice_check_netlist(netlist: str) -> dict:
        """Check a SPICE netlist for unsafe includes and file directives."""
        return _result(lambda: {"includes": ltspice.check_netlist(
            netlist, Path.home() / "EDA Agent" / "ltspice" / "check", ())})

    @mcp.tool()
    def eng_ltspice_parse_log(log_text: str) -> dict:
        """Parse LTspice measurements, warnings and errors from a log."""
        return _result(ltspice.parse_log, log_text)

    @mcp.tool()
    def eng_ltspice_parse_trace(raw_ascii: str, trace_name: str,
                                max_points: int = 2000) -> dict:
        """Extract and decimate a waveform from an ASCII LTspice RAW file."""
        def parse() -> dict:
            if not 1 <= max_points <= 100_000:
                raise ValueError("max_points must be between 1 and 100000")
            return ltspice.trace(ltspice.parse_raw_ascii(raw_ascii), trace_name, max_points)
        return _result(parse)

    @mcp.tool()
    async def eng_ltspice_run(project: str, netlist: str, timeout_s: float = 300.0,
                              model_files: list[dict] | None = None,
                              changes: dict | None = None, sweep: dict | None = None,
                              directives: list[str] | None = None) -> dict:
        """Run a netlist in a sandboxed folder using an installed LTspice.

        Returns the .meas results, errors, the traces recorded and, for .op,
        the values. Then use eng_ltspice_measure, eng_ltspice_trace or
        eng_ltspice_plot with the run_id.

        ``changes`` sets a .param or a part's value: {"vin": "24", "R1": "4.7k"}.
        ``sweep`` runs every combination of up to three: {"Rload": [1, 10, 100]}.
        ``directives`` adds lines, such as ".meas tran ipk MAX I(L1)".
        ``model_files`` is the list eng_ltspice_deck_from_schematic returns
        ([{path, include_as}]). Set EDA_AGENT_LTSPICE_EXE if LTspice is
        outside standard locations.
        """
        return await _off_loop(_run_ltspice, project, timeout_s, netlist_text=netlist,
                               model_files=model_files, changes=changes, sweep=sweep,
                               directives=directives)

    @mcp.tool()
    async def eng_ltspice_run_file(project: str, file: str, timeout_s: float = 300.0,
                                   changes: dict | None = None, sweep: dict | None = None,
                                   directives: list[str] | None = None) -> dict:
        """Run an existing LTspice .asc schematic, .net or .cir file.

        Works on a copy with the symbols and models it uses, so the file is
        never changed. ``changes``, ``sweep``, ``directives`` and the result
        are as in eng_ltspice_run: the way to try corners, loads and part
        values on a circuit drawn in LTspice.
        """
        return await _off_loop(_run_ltspice_file, project, file, timeout_s, changes=changes,
                               sweep=sweep, directives=directives)

    @mcp.tool()
    def eng_ltspice_runs(project: str, run_id: str = "", limit: int = 20) -> dict:
        """List a project's LTspice runs, or read one again by its run_id."""
        return _result(_ltspice_runs, project, run_id, limit)

    @mcp.tool()
    async def eng_ltspice_measure(traces: list[str], project: str = "", run_id: str = "",
                                  file: str = "", start: float | None = None,
                                  stop: float | None = None, step: int | None = None,
                                  response: bool = False, settle_band: float = 0.02,
                                  loop_gain: bool = False) -> dict:
        """Measure waveforms of a finished run, without simulating again.

        ``traces`` are names or arithmetic: "V(out)", "V(a,b)",
        "-V(in)*I(Vin)", "V(out)/V(in)". Time: average, rms, ripple
        (peak_to_peak, ac_rms), min and max with their times, frequency and
        duty. AC: gain, -3 dB points. ``start``/``stop`` (seconds or hertz)
        limit the window: use the settled part for ripple and efficiency.
        A .STEP run gives every step with its parameters and the worst case.

        ``response`` adds rise time, overshoot and settling to
        ``settle_band``; ``loop_gain`` adds crossover, phase and gain margin
        (the trace must be positive at low frequency). ``file`` reads any
        .raw, such as one saved by the LTspice window.
        """
        return await _off_loop(_measure_ltspice, project, run_id, file, traces, start, stop,
                               step, response, settle_band, loop_gain)

    @mcp.tool()
    async def eng_ltspice_plot(traces: list[str], project: str = "", run_id: str = "",
                               file: str = "", start: float | None = None,
                               stop: float | None = None, title: str = "") -> dict:
        """Draw waveforms to a PNG and return its path.

        ``traces``, ``file`` and the window are as in eng_ltspice_measure.
        Volts, amperes and each expression get their own panel; AC gives
        gain and phase. Up to 8 lines, a .STEP run counting each step.
        """
        return await _off_loop(_plot_ltspice, project, run_id, file, traces, start, stop, title)

    @mcp.tool()
    def eng_ltspice_export(folder: str, deck: str, model_files: list[dict] | None = None,
                           name: str = "deck", overwrite: bool = False) -> dict:
        """Write a deck and its vendor model files into a folder for LTspice.

        The hand-over to a person: open ``<folder>/<name>.cir`` in the
        LTspice GUI and it runs, with every included model beside it.
        ``model_files`` is the list eng_ltspice_deck_from_schematic
        returns. An existing deck is kept unless ``overwrite``.
        """
        return _result(_export_ltspice, folder, deck, model_files, name, overwrite)

    @mcp.tool()
    async def eng_ltspice_trace(project: str = "", run_id: str = "", trace_name: str = "",
                                step: int = 1, start: float | None = None,
                                stop: float | None = None, max_points: int = 2000,
                                file: str = "") -> dict:
        """Read the points of one waveform, or of arithmetic on several.

        Thinning keeps the peaks. For numbers use eng_ltspice_measure, which
        is far shorter. ``file`` reads any .raw file instead of a run.
        """
        return await _off_loop(_trace_ltspice, project, run_id, file, trace_name, step, start,
                               stop, max_points)

    if altium:
        @mcp.tool()
        async def eng_compare_live_ipc_footprint(footprint_name: str, spec: dict,
                                                  library_path: str = "",
                                                  tolerance_um: int = 20) -> dict:
            """Read a live PcbLib footprint and compare its pads to IPC geometry."""
            from ..bridge import get_bridge
            try:
                raw = await get_bridge().send_command_async(
                    "library.get_pad_geometry",
                    {"footprint_name": footprint_name, "library_path": library_path})
                return _result(_compare_ipc, _live_pads_to_um(raw), spec, tolerance_um)
            except (AltiumAIError, KeyError, TypeError, ValueError, OSError) as exc:
                return {"ok": False, "reason": str(exc)}

        @mcp.tool()
        async def eng_validate_library_live(schlib_path: str, pcblib_path: str,
                                            ruleset: dict | None = None, use_naming: bool = True,
                                            max_components: int = 200,
                                            max_footprints: int = 200,
                                            overlay_layer: str = "TopOverlay",
                                            courtyard_layer: str = "") -> dict:
            """Audit a live SchLib/PcbLib pair with eng_validate_library's checks.

            Reads every component (library.get_component_details) and every
            footprint (library.get_footprint_pads) through the existing
            library bridge commands - one round-trip per component plus
            one per footprint, so max_components/max_footprints cap the
            work on a large library; hitting a cap is reported in the
            result, not silently dropped.

            UNVERIFIED against live Altium (no SchLib/PcbLib was available
            to test against while porting this); verify against a known
            library pair before relying on it.

            Altium has no per-footprint "this is the courtyard/silkscreen
            layer" API (board-level LayerObject_V7.Kind is the closest, but
            is unset in most vendor libraries), so this isolates those
            tracks by LAYER NAME, which you supply: overlay_layer (default
            "TopOverlay", Altium's own default) for silkscreen, and
            courtyard_layer (default "" - unknown) for the courtyard. Set
            courtyard_layer to your library's actual courtyard layer (often
            a named Mechanical layer, e.g. "Mechanical13") to also get
            courtyard and pin-1-marker checks; left blank, those two checks
            are skipped rather than reporting a false "no courtyard" on
            every single footprint (see libcheck.audit_footprint's
            has_full_geometry). Pad spacing, numbering, origin, IPC-name
            consistency, symbol pin checks, footprint-link resolution,
            pin-vs-pad counts, and (with a ruleset) parameter checks always
            use real geometry regardless.
            """
            try:
                policy = naming.NamingPolicy() if use_naming else None
                symbols, footprints, meta = await _fetch_live_library(
                    schlib_path, pcblib_path, max_components, max_footprints,
                    overlay_layer, courtyard_layer)
                result = libvalidate.validate(
                    symbols, footprints, naming=policy, ruleset=ruleset,
                    has_full_footprint_geometry=bool(courtyard_layer))
                return {"ok": True, **result, **meta}
            except (AltiumAIError, KeyError, TypeError, ValueError, OSError) as exc:
                return {"ok": False, "reason": str(exc)}

        @mcp.tool()
        async def eng_eco_preview_live(project_path: str = "", bom_limit: int = 5000) -> dict:
            """Build eng_eco_preview's sch/pcb views from eda-agent's existing reads, then diff.

            sch comes from one project.get_bom call (components, footprints
            and pin-nets together); pcb comes from pcb.get_components plus a
            paginated sweep of pcb.get_pad_properties. A BOM truncated at
            bom_limit is refused rather than diffed against partial data -
            raise bom_limit instead of trusting a partial result.

            UNVERIFIED against live Altium; verify on a project with one
            added/removed component and one footprint swap before relying
            on it for anything that gates an actual ECO.
            """
            try:
                sch, truncated = await _fetch_live_sch_view(project_path or None, bom_limit)
                if truncated:
                    return {"ok": False, "reason":
                            f"BOM has more than {bom_limit} components; raise bom_limit "
                            "rather than diff against a partial component list"}
                pcb = await _fetch_live_pcb_view()
                return _result(eco_preview.diff, sch, pcb)
            except (AltiumAIError, KeyError, TypeError, ValueError, OSError) as exc:
                return {"ok": False, "reason": str(exc)}

        @mcp.tool()
        async def eng_ltspice_deck_from_schematic(
            analysis: str,
            ground_net: str = "GND",
            on_missing_model: str = "refuse",
            title: str = "",
            extra_directives: list[str] | None = None,
        ) -> dict:
            """Build an LTspice deck from the schematic open in Altium.

            The missing half of the LTspice workflow: eng_ltspice_run
            takes deck text, and until now you had to write that text
            yourself. This reads the live sheet instead -- every
            component's SPICE classification (the same pass
            sim_get_readiness reports) plus the pin-to-net connectivity
            -- and emits the deck.

            It does NOT run anything. Read the report first, then hand
            the deck to eng_ltspice_run, which sandboxes and
            safety-checks it. Two parts of the report earn that pause:

            - `pin_order_assumptions` names every diode, transistor and
              FET whose node order was taken from pin NUMBER order.
              SPICE reads terminals positionally, so a wrong order
              simulates perfectly and answers wrongly. Passives are
              never listed: their order cannot be wrong.
            - `skipped` says why each omitted part was left out, and
              `net_renames` lists nets whose names SPICE could not take.

            Args:
                analysis: the directive, without the dot: "tran 1m",
                    "ac dec 100 1 1meg", "op". Checked against the
                    analyses LTspice knows rather than interpolated.
                ground_net: the net that becomes SPICE node 0 (default
                    "GND"). A deck where nothing matched is refused: no
                    node 0 means it will not converge, or will solve a
                    different circuit.
                on_missing_model: what to do about parts needing a
                    manufacturer model. "refuse" (default) emits nothing
                    and names them; "placeholder" emits everything else
                    and leaves them as comments, so the deck is a
                    starting point rather than something that runs. The
                    same applies to a part whose model pins could not be
                    matched (see pin_map_problems).
                title: first-line comment.
                extra_directives: lines placed before the analysis, e.g.
                    [".include mymodels.lib"].

            Returns:
                ok, deck, emitted, skipped, pin_order_assumptions,
                net_renames, missing_models.
            """
            from ..bridge import get_bridge
            from ..engineering import spice_netlist

            try:
                bridge = get_bridge()
                readiness = await bridge.send_command_async(
                    "generic.get_simulation_readiness", {})
                if not isinstance(readiness, dict):
                    return {"ok": False, "reason": "unreadable readiness response"}

                ready = list(readiness.get("ready") or [])
                needs_primitive = list(readiness.get("needs_primitive") or [])
                needs_file = list(readiness.get("needs_file") or [])
                # SpicePrefix written but no Altium SIM link: Altium's own
                # netlister refuses these, LTspice does not need the link.
                no_link = list(readiness.get("no_sim_model") or [])
                components = ready + no_link + needs_primitive + needs_file
                if not components:
                    return {"ok": False, "reason":
                            "no components on the active schematic, or no "
                            "schematic is focused"}

                designators = [str(c.get("designator", "")).strip()
                               for c in components if c.get("designator")]
                # The command is get_connectivity_BATCH; the tool that wraps
                # it is named proj_get_connectivity_many, and the two do not
                # match.
                conn = await bridge.send_command_async(
                    "project.get_connectivity_batch",
                    {"designators": "~~".join(designators)})
                by_designator = {
                    str(c.get("designator", "")): list(c.get("pins") or [])
                    for c in (conn.get("components") or [])
                } if isinstance(conn, dict) else {}

                from .spice_models import collect_models
                models, model_notes = await collect_models(bridge, ready + no_link)

                result = spice_netlist.build_deck(
                    components, by_designator,
                    models=models,
                    analysis=analysis,
                    ground_net=ground_net,
                    title=title or "eda-agent generated deck",
                    extra_directives=tuple(extra_directives or ()),
                    missing_models=tuple(
                        str(c.get("designator", "")) for c in needs_file),
                    on_missing_model=on_missing_model,
                )
                payload = result.to_dict()
                if model_notes:
                    payload["model_notes"] = model_notes
                if payload.get("ok"):
                    payload["next_step"] = (
                        "review pin_order_assumptions and pin_map_problems, then "
                        "pass `deck` and `model_files` to eng_ltspice_run(project, "
                        "netlist=deck, model_files=model_files), or to "
                        "eng_ltspice_export to open it in LTspice")
                return payload
            except (AltiumAIError, KeyError, TypeError, ValueError, OSError) as exc:
                return {"ok": False, "reason": str(exc)}

        @mcp.tool()
        async def eng_ltspice_compare_schematic(
            ltspice_file: str,
            ground_net: str = "GND",
            designator_map: dict[str, str] | None = None,
            pin_maps: dict[str, list[str]] | None = None,
        ) -> dict:
            """Compare an LTspice circuit with the schematic open in Altium.

            For a circuit designed or proven in LTspice (a vendor reference
            design, a tuned filter) that the board must reproduce. Reports
            parts on one side only, R/L/C values that differ as numbers
            (``4K7`` = ``4.7k``), and wiring differences. Nets are paired by
            the terminals they join, since names rarely agree (``N003``
            against ``VOUT``). Read-only on both sides.

            Args:
                ltspice_file: full path of an LTspice .asc (netlisted by
                    the installed LTspice in a sandbox folder), or a
                    .net/.cir netlist.
                ground_net: the Altium net that is SPICE node 0.
                designator_map: LTspice designator -> Altium designator,
                    when the two are numbered differently.
                pin_maps: per Altium designator, the Altium pin number(s)
                    for each LTspice node of a subcircuit, in node order
                    (``{"U1": ["3", "1", "2"]}``). D/Q/M parts with A/K,
                    C/B/E or D/G/S pin names need none.

            Returns:
                match, parts_compared, only_in_ltspice, only_in_altium,
                value_differences, wiring_differences,
                nets_merged_in_altium, net_map, unchecked.
            """
            from ..bridge import get_bridge
            from ..sim import ltspice_compare

            try:
                path = Path(ltspice_file)
                if not path.is_absolute() or not path.is_file():
                    return {"ok": False, "reason": "ltspice_file must be the full path "
                                                   "of an existing file"}
                source: dict = {"file": str(path)}
                if path.suffix.lower() == ".asc":
                    made = _ltspice_runner().netlist_from_schematic("compare", path)
                    text = made["text"]
                    source.update(netlisted_by_ltspice=True, run_id=made["run_id"])
                elif path.suffix.lower() in (".net", ".cir", ".sp", ".spi", ".txt"):
                    text = ltspice.read_text_auto(path)
                else:
                    return {"ok": False, "reason": "give an .asc, .net or .cir file"}
                parsed = ltspice_compare.parse_netlist(text)
                if not parsed["parts"]:
                    return {"ok": False, "reason": "no circuit elements found in the file"}

                bridge = get_bridge()
                readiness = await bridge.send_command_async(
                    "generic.get_simulation_readiness", {})
                comps = [c for k in ("ready", "no_sim_model", "needs_primitive", "needs_file")
                         for c in (readiness or {}).get(k) or []]
                designators = [str(c.get("designator", "")) for c in comps
                               if c.get("designator")]
                if not designators:
                    return {"ok": False, "reason": "no components on the active schematic"}
                conn = await bridge.send_command_async(
                    "project.get_connectivity_batch", {"designators": "~~".join(designators)})
                pins = {str(c.get("designator", "")): list(c.get("pins") or [])
                        for c in (conn or {}).get("components") or []}
                altium = [{"designator": str(c.get("designator")),
                           "value": c.get("value") or c.get("suggested_value")
                           or c.get("comment") or "",
                           "pins": pins.get(str(c.get("designator")), [])} for c in comps]
                report = ltspice_compare.compare(parsed, altium, ground_net=ground_net,
                                                 designator_map=designator_map,
                                                 pin_maps=pin_maps)
                return {"ok": True, "source": source, **report}
            except (AltiumAIError, KeyError, TypeError, ValueError, OSError) as exc:
                return {"ok": False, "reason": str(exc)}
