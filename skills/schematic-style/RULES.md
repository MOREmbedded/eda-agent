<!-- Generated from rules.yaml by `eda-agent skills render`. Edit rules.yaml, not this file. -->

# Rules: schematic-style

Each rule has a stable id. Query them with `eda-agent skills rules --category <c> --applies-to <a>`.

## schematic

- **MUST** `reference.keep-nets-sheets-dnp` (schematic; backend: Altium): A ported design keeps the reference's net names, sheet split and designators (every rename recorded), and keeps DNP parts drawn and marked not fitted.

- **MUST** `reference.match-bom-first` (bom; backend: Altium): Before creating any part for a ported design, match the reference BOM against the managed library with altium365_match_bom; create only the lines it puts in tiers reuse_models and create.
  Check: tool: altium365_match_bom, automated: yes

- **MUST** `reference.substitution-needs-yes` (bom; backend: Altium): A generic or other substitute for a reference part is used only after the user approves it; generic matches are put to the user as one batch.

- **MUST** `schematic.part-values-visible` (schematic; backend: Altium): Every part shows its designator, value and the ratings that matter for it (voltage, tolerance, dielectric, power).

- **MUST** `schematic.power-up-ground-down` (schematic; backend: Altium): Supply ports point up and sit above their symbol, ground ports point down and sit below; power ports are never drawn sideways or upside down.
  Source: Altium resources, creating elegant and readable schematics

- **MUST** `schematic.unused-pins-terminated` (schematic; backend: Altium): Unused IC pins are terminated as the datasheet asks (tied, pulled or left open with a no-connect marker), never left floating by accident.

- **SHOULD** `schematic.decap-at-pin` (schematic; backend: Altium): Decoupling capacitors are drawn next to the supply pin they serve, carrying that pin's net, not collected in a corner.

- **SHOULD** `schematic.flow-left-to-right` (schematic; backend: Altium): Signals flow left to right; inputs on the left, outputs on the right.
  Source: Altium resources, creating elegant and readable schematics

- **SHOULD** `schematic.net-labels-between-blocks` (schematic; backend: Altium): Nets that leave a block use net labels or ports; wires stay inside a block; no four-way junctions.

- **SHOULD** `schematic.one-function-per-sheet` (schematic; backend: Altium): Each sheet holds one function (power, MCU, one interface); the top sheet is a block diagram of sheet symbols.
