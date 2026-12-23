# PCB toolkit: calculators with a field solver behind them

The **Calculators** tab of the dashboard (key `0`) and the `pcb_calc`
tool family carry 44 calculators for the questions a board
designer asks every day: what impedance is this trace, how wide for 100
ohm differential, how hot does this trace get at 5 A, what does this via
cost, how much crosstalk, where do these planes resonate.

They cover the ground of the well-known desktop PCB toolkits. Everything
here is written from published physics and standards; no code, data
tables or artwork come from any other tool.

Two things set them apart from a page of formulas:

- **Impedance, differential pairs and crosstalk are solved, not looked
  up.** A 2D field solver works on the real cross-section: trapezoidal
  traces, solder mask, silkscreen, surface finish, a prepreg with a
  different Er above the trace, offset stripline, coplanar grounds of finite width. The published
  closed form is shown beside the result as a cross-check.
- **Trace and via current come from a thermal model of your board**: its
  thickness, laminate, copper planes and their distance, air flow and
  orientation. That is the physics IPC-2152 measured and IPC-2221's
  1950s chart left out.

Every result names its model, its status (`exact`, `solver`,
`published` or `estimate`), its expected accuracy and its sources.

## Using it

**Dashboard.** Open the dashboard, press `0` or click *Calculators*.
Pick a calculator on the left (press `/` to search, Enter to open the
first match), type values (each length takes mil, mm, um, in or oz),
and the result updates as you type. Inputs are grouped (geometry,
material, operating point); copper roughness and the board around a hot
trace fold away. Impedance structures show the solved cross-section as
an engineering drawing: copper, laminate, solder mask, silkscreen,
planes and dimension lines carrying your values; vias, traces, plane pairs,
padstacks, BGA lands and small circuits get a drawing built from their
inputs. Point at an input to light up its dimension. *Fill from the
board* reads the layer stack of the board shown and fills copper
thickness, dielectric height and Er for the layer you pick; filled
fields are marked green. *Copy* puts the results and inputs on the
clipboard as tab-separated text.

**AI / MCP.** The same calculators, by name:

```text
pcb_calc kind=toolkit                           # every calculator, by group
pcb_calc kind=toolkit args={"calculator": "edge_coupled_stripline"}
                                                # that calculator's inputs, defaults and units
pcb_calc kind=toolkit args={"calculator": "edge_coupled_stripline",
                            "inputs": {"w": "4 mil", "s": "5 mil",
                                       "h1": "5 mil", "h2": "5 mil",
                                       "er": 3.9, "frequency": "5 GHz"}}
                                                # the result ("inputs": {} runs the defaults)
pcb_calc kind=toolkit_board                     # the open board's stack as inputs
```

A value is a number in the input's default unit, a string with a unit
(`"0.2 mm"`, `"2.4GHz"`, `"1 oz"`), or `{"value": 5, "unit": "mil"}`.
Units are case-tolerant except where case changes the meaning: `MA` is
refused rather than read as `mA`.

**Python.**

```python
from eda_agent.engineering import toolkit
r = toolkit.run("microstrip", {"w": "6 mil", "h": "4 mil", "er": 4.2})
r["outputs"][0]["display"]      # '53.88 Ω'
```

## The field solver

`engineering/toolkit/bem.py`. A boundary-element solve of the real
cross-section: charge sits only on the copper faces and on the
boundaries between dielectrics, and the reference planes are exact
(image charges), so there is no grid and no box around the trace. A
sloped etch is a sloped face, not a staircase. From the capacitance
matrices with the dielectrics (C) and in vacuum (C0) it gets

- L = mu0 eps0 C0^-1, Z0 = 1 / (c sqrt(C C0)), Er_eff = C / C0;
- odd, even, differential and common-mode impedance from the 2 x 2
  matrices (for unequal lines, from the full characteristic impedance
  matrix);
- dielectric loss, by solving with complex permittivities;
- conductor loss and internal inductance from the surface current on
  every copper face, return planes included, each face with its own
  surface impedance;
- near- and far-end crosstalk coefficients from L and C.

Each structure is solved twice, the second time with every panel
halved, and extrapolated. A single line takes about 0.1 s, a masked
pair 0.3 s, a coplanar pair up to 2 s.

### What is in the cross-section

| Effect | How it is modelled |
|---|---|
| Solder mask | A layer of its own Er and tan d that follows the copper, with separate thicknesses on the laminate, over the trace and in the gap of a pair |
| Silkscreen | Legend ink on top of the mask, with its own Er |
| Surface finish | ENIG, ENEPIG, hard gold, immersion silver, immersion tin, HASL: the metal layers on the top and side faces of the trace, as a layered conductor. Nickel is magnetic, with its permeability falling with frequency |
| Etch | Trapezoid: the top narrower than the base |
| Resin beside the trace | Its own Er in a stripline (the prepreg that fills between the traces) |
| Copper roughness | Huray, cannonball-Huray (from the foil's Rz), Hammerstad, Groisse, or a plain factor; on all faces or only the laminate side. It raises inductance as well as loss |
| Er(f) and tan d(f) | Djordjevic-Sarkar wideband Debye, causal, for the laminate, mask and ink |
| Dispersion | Full-wave (spectral-domain) solve of the layers, mask and silkscreen included, for single and paired traces on an outer or covered layer. Coplanar lines have none |

Two impedances are reported. **Z0 / Zdiff** is the lossless figure that
fabs quote and other field solvers print. **Z0 with skin effect and
loss at f** is the magnitude a frequency-domain measurement sees; it is
a little higher because the current inside the copper adds inductance.

A finish is plated only on copper the mask leaves bare. With mask over
the trace the calculator leaves it out and says so.

### Three independent methods

*Engine* picks the method. **Field solver** is the boundary-element
solve. **Field solver, checked by a second solver** also runs
`fdsolver.py`, a finite-difference solver that shares no numerics with
it, and reports the difference. **Closed form** is the published
formula. A third method, a spectral-domain solve
(`tests/toolkit/spectral_reference.py`), checks layered cases in the
tests.

### Measured accuracy

These are the checks in `tests/toolkit/`, against results that do not
depend on the solver.

| Quantity | Reference | Agreement |
|---|---|---|
| Stripline Z0, zero thickness | Cohn 1954, exact conformal map | within 0.005 % |
| Edge-coupled stripline, odd and even mode | Cohn 1955, exact | within 0.02 % |
| Square coaxial line | exact | within 0.01 % |
| Microstrip in air | Hammerstad-Jensen 1980 | within 0.01 % |
| Microstrip under mask, mask and silkscreen, masked pair, stripline with different core and prepreg | spectral-domain solve | within 0.015 % |
| Masked pair, rectangular copper | finite differences | within 0.05 % |
| Masked pair, trapezoidal copper | finite differences (which turn the slope into a staircase) | within 0.3 % |
| Dispersion of a single microstrip, to 60 GHz | Kirschning-Jansen 1982 (its authors: 0.6 %) | within 0.4 % |
| Dielectric loss, homogeneous line | pi f sqrt(Er) tan d / c, exact | within 0.2 % |
| Conductor loss, stripline, smooth copper | eddy-current solve of the copper's interior | within 4 % |

And against commercial field solvers, for two real stackups whose
results were
[published on the SI-list in 2018](https://www.freelists.org/post/si-list/2D-Field-Solver-Comparisons,2):

| Zdiff | This solver | Simbeor | Si9000 | HyperLynx |
|---|---|---|---|---|
| Stripline pair | 99.9 or 101.1 | 100.8 | 100.6 | 100.1 |
| Microstrip pair with solder mask | 105.8 | 105.2 | 107.3 | 106.3 |

The two stripline figures are the two ways to read the post, which does
not say which Er the resin beside the traces has. The spread between
the commercial tools is about 1 % to 2 %; this solver falls inside or
within 0.3 % of it. These are published figures: neither Simbeor nor
the others were run for this comparison.

What the solver does not do:

- The copper's shape is solved quasi-statically and dispersion is put on
  top of it, computed for flat strips. A coplanar line gets no
  dispersion at all.
- Copper loss is a surface effect. Below about 10 MHz on 1 oz copper
  the current fills the trace and the DC resistance applies instead.
- It knows nothing about glass weave, or how a fab's resin flows and
  mask cures. Mask and ink Er are rarely published; 3.5 is a typical
  value, not a measured one.
- Two broadside lines with no plane at all are solved by finite
  differences alone.
- The signal-integrity channel model takes its capacitance from this
  solver, but adds no dispersion.

Real boards also carry a +/-10 % impedance tolerance from etching and
pressing, which no calculation removes: for a controlled-impedance
order, your fab's stack-up report rules.

### The same solver in layout work

Every tool that turns an impedance into a trace width uses this solver,
so the calculator, the router and the rules cannot disagree:

| Tool | What it takes from the solver |
|---|---|
| `pcb_calc_impedance`, `pcb_calc_trace_width_for_impedance` | Impedance of a width, width for an impedance (`solder_mask_mils`, 0.6 by default) |
| `pcb_route_brief` | Widths for each impedance class, on each layer of the open board, with the board's own solder mask when the stack gives one |
| Routing review | Impedance of the copper as routed |
| `pcb_apply_impedance_rules`, `design_synthesize_rules` | Width rules |
| Fab stackup library | Widths for every layer, offset inner layers included |

`pcb_calc kind=toolkit` gives the full set of inputs (silkscreen,
finish, roughness, etch). From Python:

```python
from eda_agent.engineering.toolkit.line import Line, impedance, width_for

outer = Line("microstrip", h=4.0, er=4.2, mask=0.6)        # mils
impedance(outer, width=5.0, gap=5.0)                       # zodd, zdiff, er_eff ...
width_for(outer, target=100.0, gap=6.0)                    # mils, or None if out of reach
```

## The trace thermal model

`engineering/toolkit/thermal_fv.py`. A finite-volume solve of the
board's cross-section through the trace:

- Joule heat I^2 rho(T) / A, with copper's resistivity following its own
  temperature;
- conduction through an anisotropic laminate (FR-4: 0.81 W/mK in plane,
  0.29 through), through copper planes at their depth, and through
  solder mask;
- natural or forced convection from both faces (Lloyd-Moran,
  Raithby-Hollands, Churchill-Chu) and radiation, each at the surface
  temperature it produces, iterated to convergence.

Checks: a full-width heater matches the one-dimensional heat balance by
hand within 2 %; the grid changes the answer by less than 1 %; the
inverse solves (current for a rise, width for a current) round-trip
within 1 %; and a close plane cuts the rise by more than 40 %, as
IPC-2152 found.

How to read it against the charts: IPC-2152's main chart is a
conservative envelope (polyimide board, no planes, still air), and
IPC-2221's is older still. Each result shows the IPC-2221 current for
the same rise so the difference is visible. The model's own
uncertainty is the board around the trace: other heat sources, copper
pours, enclosure and air path are not in a cross-section; those need
a board-level thermal analysis.

## Calculators

### Conductor

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Trace current and temperature rise | `trace_current` | Current, width or temperature rise of a trace, solved for your board's thickness, planes, laminate and air (the physics IPC-2152 measured). | 2D thermal cross-section of the board (finite volume), rho(T), convection + radiation | solver |
| Conductor resistance, skin effect, voltage drop | `conductor_properties` | DC and AC resistance of a trace at a temperature and frequency. | R = rho(T) L / A; skin effect from the bar's surface | exact |
| Fusing current (Onderdonk) | `fusing_current` | The current that melts a trace in a given time. A destruction limit, not a rating. | Onderdonk's equation (adiabatic) | published |
| Minimum conductor spacing (IPC-2221) | `conductor_spacing` | Electrical clearance for a peak voltage between two conductors. | IPC-2221 Table 6-1 (A/B revision classes) | published |

### Impedance

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Microstrip | `microstrip` | Trace on an outer layer over one reference plane, with optional solder mask. | Field solver + full-wave dispersion | solver |
| Embedded microstrip | `embedded_microstrip` | Outer-layer style trace buried under more dielectric (coated, or under a prepreg with no plane above). | Field solver + full-wave dispersion | solver |
| Stripline (symmetric or offset) | `stripline` | Inner-layer trace between two planes. Unequal heights give the offset (asymmetric) case. | Field solver | solver |
| Dual stripline | `dual_stripline` | Two signal layers between two planes; the trace is on one of them. | Dual stripline as offset stripline: Field solver | solver |
| Coplanar waveguide | `coplanar` | Trace with ground copper either side on the same layer, with or without a plane below. | Field solver | solver |
| Effective dielectric constant | `er_effective` | Er_eff of a microstrip at a frequency, Hammerstad-Jensen with Kirschning-Jansen dispersion. | Hammerstad-Jensen 1980, Kirschning-Jansen 1982 | published |
| Laminate Er(f) and tan d(f) | `laminate_er` | Causal frequency dependence of a laminate from one data-sheet point (Djordjevic-Sarkar). | Wideband Debye (Djordjevic-Sarkar 2001) | published |
| Width for a target impedance | `width_for_impedance` | Trace width that gives a target Z0 or Zdiff, for any structure, solved with the field solver. | Field solver, Microstrip, bisection on width | solver |

### Differential pairs

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Edge-coupled microstrip | `edge_coupled_microstrip` | Differential pair on an outer layer over a plane, with optional solder mask. | Field solver, edge-coupled microstrip + full-wave dispersion | solver |
| Edge-coupled embedded microstrip | `edge_coupled_embedded` | Differential pair buried under a dielectric with no plane above. | Field solver, embedded edge-coupled microstrip + full-wave dispersion | solver |
| Edge-coupled stripline | `edge_coupled_stripline` | Differential pair on an inner layer between two planes, centred or offset. | Field solver, edge-coupled stripline | solver |
| Broadside-coupled stripline | `broadside_coupled_stripline` | Pair stacked on two adjacent layers, with planes above and below (shielded) or without. | Field solver, broadside-coupled shielded stripline | solver |
| Coplanar differential pair | `coplanar_diff` | Differential pair with ground copper either side, with or without a plane below. | Field solver, coplanar differential pair | solver |

### Via

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Via current and properties | `via_properties` | Barrel resistance, current for a temperature rise, thermal resistance, inductance, capacitance, impedance and resonance of a plated via. | Barrel as an unrolled conductor on the board (IPC-2152 equivalence), parasitics from Johnson & Graham | solver |
| Differential via pair | `via_pair` | Differential and single impedance of a via pair through a plane stack (two-wire and coaxial models). | Two-wire line (exact for parallel cylinders in a uniform dielectric) | estimate |

### Planes and PDN

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Plane pair: capacitance, resonances, impedance | `plane_pair` | Capacitance of a power/ground plane pair, its cavity resonances, and the impedance seen at a port across frequency. | Parallel-plate capacitance; cavity modal sum (Lei et al. 1999) | exact |
| PDN target impedance | `pdn_target` | Target impedance of a supply from its voltage, ripple budget and transient current. | Z_target = V * ripple / I_step (Smith, Novak) | published |

### Crosstalk

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Crosstalk between two traces | `crosstalk` | Near- and far-end crosstalk between two parallel traces, from the field solver's L and C matrices. | Field-solver L/C matrices, weak-coupling crosstalk | solver |

### Signal and timing

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Wavelength | `wavelength` | Wavelength of a signal on a line with a given effective Er, and the usual fractions. | lambda = c / (f sqrt(Er_eff)) | exact |
| Bandwidth, rise time and critical length | `rise_time_bandwidth` | Signal bandwidth from rise time, and the trace length beyond which it needs to be treated as a transmission line. | BW = 0.35/tr (Gaussian edge); knee 0.5/tr; l_crit = frac*tr/tpd | published |
| PPM and frequency tolerance | `ppm` | Frequency error of a crystal or oscillator in ppm and Hz, both directions. | df = f0 * ppm / 1e6 | exact |

### Thermal

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Junction temperature | `junction_temperature` | Device junction temperature from power and thermal resistances, and the power allowed for a junction limit. | Tj = Ta + P * theta (series thermal resistances) | exact |

### Ohm's law and passives

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Ohm's law | `ohms_law` | Any two of voltage, current, resistance and power give the other two. | V = I R, P = V I | exact |
| Reactance and resonance | `reactance` | Reactance of a capacitor and an inductor at a frequency, and their resonance. | Xc = 1/(2 pi f C), Xl = 2 pi f L, f0 = 1/(2 pi sqrt(LC)) | exact |
| Series and parallel R, L, C | `series_parallel` | Combine resistors, inductors or capacitors in series and in parallel. | Series adds, parallel adds reciprocals (C the other way round) | exact |
| Voltage divider | `voltage_divider` | Output voltage, current and resistor power of a two-resistor divider, loaded or not. | Vout = Vin R2' / (R1 + R2'), R2' = R2 || Rload | exact |
| LED series resistor | `led_resistor` | Series resistor for an LED, its power, and the nearest E-series values. | R = (Vs - n Vf) / I | exact |
| Pi and T attenuator pads | `attenuator` | Resistor values for a matched Pi or T attenuator. | Matched symmetric pads, K = 10^(dB/20) | exact |
| Crystal load capacitors | `crystal_load` | Load capacitor values for a Pierce oscillator from the crystal's specified load. | C1 = C2 = 2 (CL - Cstray) | exact |
| RC / RL time constant and cutoff | `rc_time` | Time constant and -3 dB frequency of a first-order RC or RL network. | tau = RC or L/R, fc = 1/(2 pi tau) | exact |
| Planar spiral inductor | `planar_inductor` | Inductance of a square, hexagonal, octagonal or circular spiral on a PCB. | Mohan et al. 1999: current-sheet and modified Wheeler | published |

### Padstack and layout

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Padstack from drill | `padstack` | Pad diameters for a plated hole from its drill, the required annular ring and the fab's registration allowance (IPC-2221 / IPC-2222). | Pad = hole + 2 x annular ring + fab allowance (IPC-2221 9.1.1) | exact |
| BGA land and breakout | `bga_land` | Land size for a BGA ball (IPC-7351 reduction), and the widest trace that fits between two lands. | IPC-7351B BGA land reduction; breakout geometry | published |
| Traces between pads | `conductor_to_pad` | Widest trace that fits between two pads, or how many traces of a width fit. | Free gap = pitch - pad - (n + 1) spacing, shared by n traces | exact |
| Corner-to-corner (diagonal) | `corner_to_corner` | Diagonal of a rectangular or square pad, aperture or keep-out. | Pythagoras, rounded corners pulled in | exact |
| Embedded (planar) resistor | `embedded_resistor` | Resistance of a printed or buried thin-film resistor from its sheet resistance and shape. | R = Rs x squares x (1 + TCR dT) | exact |

### Conversions and reference

| Calculator | Name | What it gives | Model | Status |
|---|---|---|---|---|
| Wire gauge (AWG) | `wire_gauge` | Diameter, area and resistance of an AWG wire. | ASTM B258 diameter law; copper resistivity at T | exact |
| Drill sizes | `drill_chart` | Nearest standard metric and fractional-inch drills for a hole. | Metric drills in 0.05 mm steps; fractional inch in 1/64 | exact |
| Unit conversion | `unit_convert` | Convert a value between units of the same kind. | Exact unit definitions | exact |
| dB, dBm, volts and watts | `db_convert` | Convert between dBm, watts and RMS volts in a system impedance, and dB ratios. | P = 1 mW x 10^(dBm/10), V = sqrt(P Z) | exact |

## Limits worth knowing

- **Via inductance and capacitance** are Johnson and Graham's rules of
  thumb (+/-20 to 30 %). The barrel's resistance, thermal resistance and
  current are computed properly. For signal-integrity sign-off of a via,
  use a 3D solver (`sim_openems_*`, see [EMI/EMC and RF](EMC_RF.md)).
- **Conductor spacing** values are transcribed from secondary sources
  of IPC-2221 A/B, the larger value taken where sources disagree. Safety
  standards usually ask for more.
- **Fusing current** is Onderdonk's adiabatic equation: a destruction
  limit, trustworthy below about one second.
- **PDN target impedance** is the flat first-pass target. The plane
  pair's impedance is the exact rectangular-cavity sum, without
  decoupling capacitors.

## Not the same thing as pcb-toolkit

`engineering/pcb_toolkit.py` and `eda-agent calc-cross-check` compare
the older closed-form calculators with
[pcb-toolkit](https://github.com/akiselev/pcb-toolkit), an optional
Rust program you build yourself (see
[Fab rules and calculators](FAB_AND_CALCULATORS.md)). The toolkit on
this page is native Python, needs nothing installed, and carries its
own cross-checks in every result.

## Adding a calculator

One declaration in `engineering/toolkit/` puts a calculator on the
dashboard, in the MCP tool and under test:

```python
@calculator("my_calc", "My calculator", "signal", "One line on what it gives.",
            [Input("f", "Frequency", "frequency", 1.0, "GHz", min=0.0)])
def my_calc(a):
    r = Result(model="the formula or method", status="exact")
    r.add("x", "Result", 2 * a["f"], "frequency", primary=True)
    return r
```

Inputs arrive in SI. `tests/toolkit/test_calculators.py` runs every
registered calculator on its defaults and checks that it names its
model and accuracy.
