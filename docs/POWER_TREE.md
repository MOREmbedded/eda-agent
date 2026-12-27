# Power tree planning

The current, power and voltage of every rail in every operating mode, before
or after the schematic exists, with a block diagram and an
[LTpowerPlanner III](https://www.analog.com/en/lp/ltpowercad.html) file of
the same supply.

| Tool | What it does | Needs Altium |
|---|---|---|
| `design_calc_power_tree` | Solves a tree in every mode, checks the limits, draws it, writes the `.ltp3` file. Also reads `.ltp3` files | No |
| `design_plan_power_tree` | Drafts a tree from the open project's compiled netlist | Reads only |

Ask for it in words: "draft the power tree of this project, take the
currents from the datasheets, and show me sleep and full load".

## The tree

A tree is YAML, JSON, or the same mapping passed to the tool. Rails join the
parts: a source or regulator names the `rail` it makes, and what it feeds
says `from`.

```yaml
name: Sensor hub
ambient_c: 40
modes:                       # or a plain list: [sleep, active]
  sleep:    {share: 0.95}    # part of the time, for the average
  active:   {share: 0.05}
parts:
  - {id: BAT, kind: source, rail: VBAT, v: 7.4, v_min: 6.0, v_max: 8.4,
     r: 80m, i_max: 3, capacity_ah: 2.6}
  - {id: U1, kind: converter, topology: buck, from: VBAT, rail: +3V3,
     v_out: 3.3, tol_pct: 1.5, i_max: 1, iq: 2.5u,
     eff: [[10u, 75], [1m, 88], [0.1, 92], [1, 89]]}
  - {id: U2, kind: ldo, from: +3V3, rail: +1V8, v_out: 1.8, tol_pct: 1,
     i_max: 0.3, dropout: 0.25, theta_ja: 180}
  - {id: MCU, kind: load, from: +3V3, v_min: 2.7, v_max: 3.6,
     i: {sleep: 4u, active: 35m}, i_max: {sleep: 12u, active: 80m}}
  - {id: Sensor, kind: load, from: +1V8, i: 12m, i_max: 20m, off_in: sleep}
```

| Kind | Fields |
|---|---|
| all | `id`, `part` (its number), `name`, `note`, `off_in` (modes in which it is off) |
| `source` | `rail`, `v`, `v_min`, `v_max`, `i_max`, `r` (its own resistance), `capacity_ah` |
| `converter` | `from`, `rail`, `v_out`, `tol_pct` (or `v_out_min`, `v_out_max`), `i_max`, `eff`, `eff_tol`, `topology`, `iq`, `i_off`, `v_in_min`, `v_in_max`, `theta_ja`, `tj_max`; several rails as `outputs` |
| `ldo` | as a converter, with `dropout` and without `eff` |
| `series` | fuse, bead, load switch, diode: `from`, `rail`, `r`, `drop`, `i_max`, `p_max` |
| `load` | `from`, `i` and `i_max`, or `p` and `p_max` for a constant power; `v_min`, `v_max` it needs |

Units are V, A, W, ohm, Ah and C, with the prefixes p, n, u, m, k and M:
`150m`, `"20 uA"`. A load's currents, and any part's `from`, may be one value
or one per mode with a `default`, so a supply that runs from USB in one mode
and a battery in another is `from: {usb: VBUS, default: VBAT}`.

## What is calculated

Each mode is solved for typical figures and for the worst case.

| Figure | Conditions |
|---|---|
| Typical | Nominal voltages, typical currents |
| Highest current, lowest voltage | Sources at their minimum, every load at its maximum, regulators at the top of their tolerance for the power they take and at the bottom for what they feed, efficiency down by `eff_tol` |
| Highest loss of an LDO, highest input power | The same loads with sources at their maximum |
| Highest voltage | No load, everything at the top of its tolerance |

The worst case is a bound: it assumes that every load peaks at once. Split
the modes finer where that is too hard.

- **Converter**: the input power is the output power over the efficiency,
  plus `iq` at the input voltage. A curve is read on a logarithmic current
  axis. Below its first point the loss stays what it was there, unless `iq`
  is given.
- **LDO**: takes its load current plus `iq`, and turns the voltage across it
  into heat.
- **Resistance**: a constant-power load behind it is solved exactly, and a
  rail that cannot deliver the power is reported as collapsing.
- **Averages**: with a `share` for each mode, the average power and current,
  and the battery's life at its full `capacity_ah`. Self-discharge, ageing
  and cut-off are not included.

`findings` lists each limit that is broken (error) or closer than
`margin_pct`, 20 by default (warning): output current, input range, LDO
dropout, topology, the supply window of a load, loss and junction
temperature. `sizing` gives each part's worst case over all modes and the
current rating it needs. A load with no current is counted as 0 and listed
in `unknown_loads`; the result is then never a pass.

Not modelled: start-up and inrush, load steps, sequencing, two sources
sharing one rail at once, and efficiency that changes with input voltage
(give the curve for the input voltage that matters).

## The files

Each run writes, to `power-trees` in the workspace or to `out_dir`:

- one diagram per mode, as SVG and as PNG (the PNG needs Edge or Chrome).
  `sch_place_image` puts one on a schematic sheet;
- one `.ltp3` file with two tabs per mode, *typical* and *maximum*, both at
  nominal voltages, for LTpowerPlanner's Calculate, LTpowerCAD and LTspice
  links.

In the `.ltp3` file a converter's efficiency is the one at that mode's
current. LTpowerPlanner has no field here for a quiescent current, a
shutdown current or a source's resistance, so each of these is a part of its
own, and its efficiency counts quiescent currents as loads.

## Reading LTpowerPlanner files

`design_calc_power_tree(tree_path="supply.ltp3", tab="...")` solves one tab
as a mode named *nominal* and returns its tree, ready to be given modes and
tolerances. A value the file leaves out is LTpowerPlanner's default. A
regulator's output range is the part's adjustment range there, so it is not
taken as a tolerance. LTpowerCAD loss models are not read (the plain
efficiency is used, and a note says so), and a net with several drivers is
refused.

The format has no published specification. What is known of it comes from
files the program saved and from the notes of
[ltp3-mcp](https://github.com/RomeoCoding/ltp3-mcp) (MIT); no code was
taken. LTpowerPlanner, LTpowerCAD and LTspice are trademarks of Analog
Devices, which has no part in this project.

## The draft from a schematic

`design_plan_power_tree(out_path="tree.yaml")` recognises regulators by
their pin names, follows a switcher's inductor to its rail, puts fuses,
beads and links of up to 1 ohm in series, and makes every chip with a supply
pin on a rail a load. Voltages come from rail names such as `+3V3`. A
schematic holds no currents, so `to_fill` lists what to take from the
datasheets. Recognition by name can miss a part or misread one: compare the
diagram with the schematic before relying on it.
