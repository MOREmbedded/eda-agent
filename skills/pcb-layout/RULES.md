<!-- Generated from rules.yaml by `eda-agent skills render`. Edit rules.yaml, not this file. -->

# Rules: pcb-layout

Each rule has a stable id. Query them with `eda-agent skills rules --category <c> --applies-to <a>`.

## pcb

- **MUST** `placement.crystal-at-pins` (pcb; backend: Altium): A crystal and its load capacitors sit next to the oscillator pins with no other net routed between them.
  Source: ADI Analog Dialogue, basic guidelines for mixed-signal PCB layout

- **MUST** `placement.decap-closest-same-side` (pcb; backend: Altium): Each decoupling capacitor sits on the same side as the supply pin it serves, the smallest value closest to the pin, with its plane via next to its pad; none under a BGA where it blocks rework.
  Check: tool: pcb_layout_audit, automated: partly
  Source: Siemens EDA, where to put decoupling capacitors on a PCB (2024-12-19)

- **MUST** `placement.fixed-first` (pcb; backend: Altium): Place and lock the board outline, mounting holes, connectors and every part the enclosure positions before any other part is placed.
  Why: Everything else is placed relative to them; moving them later redoes the board.

- **MUST** `placement.switcher-hot-loop` (pcb; backend: Altium): In a switching regulator, the input capacitor, the switch and the rectifier (diode or low-side FET) form the smallest possible loop on one layer; the regulator's datasheet layout example is followed.

- **MUST** `routing.brief-names-pairs` (pcb; backend: Altium): Before autorouting, the routing brief names every differential pair, clock, switching node and high-current net; nothing that matters is left to the router to guess.
  Why: PCBRouteAgent (2026) routed USB D+ and D- independently when they were not named.
  Source: PCBRouteAgent, arXiv 2611.08175

- **MUST** `routing.continuous-reference` (pcb; backend: Altium): Every high-speed or controlled-impedance net runs over an unbroken reference plane and never crosses a plane split.

- **MUST** `routing.pairs-as-pairs` (pcb; backend: Altium): Differential pairs are routed together at their coupled width and gap, length matched within the limit the interface specification gives.

- **MUST** `routing.return-via` (pcb; backend: Altium): Where a high-speed net changes layers between different reference planes, a ground (return) via is placed next to the signal via.

- **SHOULD** `placement.blocks-in-signal-order` (pcb; backend: Altium): Place sub-circuits as blocks in signal-flow order from the connectors inward; keep analog and RF blocks apart from switching and digital ones.
  Source: ADI Analog Dialogue, basic guidelines for mixed-signal PCB layout

- **SHOULD** `placement.reference-layout-seed` (pcb; backend: Altium): When the reference design the circuit comes from ships a PCB, copy each block's relative part positions and rotations from it (decoupling, crystal, regulator hot loop, RF chain) before running a placer.
  Why: A vendor layout is validated; the placer then only legalises.

- **SHOULD** `placement.rf-straight-line` (pcb; backend: Altium): RF parts are placed in signal order so the matched line runs straight; an antenna sits at the board edge with the keep-out its datasheet asks for.

- **SHOULD** `routing.bga-dogbone` (pcb; backend: Altium): BGA fan-out uses dog-bone vias; inner balls escape on inner layers, outer rows on the top layer where pitch leaves room for a track between balls.
  Source: Altera Agilex 5 PCB design guidelines, fan-out and routing strategy

- **SHOULD** `routing.corners` (pcb; backend: Altium): Tracks turn in 45 degree steps or arcs, never 90 degree corners.

- **SHOULD** `routing.neck-down-at-pad` (pcb; backend: Altium): A track keeps its full width up to the pad and necks down only in the last segment where the pad is narrower.

- **SHOULD** `routing.order` (pcb; backend: Altium): Route in this order: BGA and fine-pitch fan-out, differential pairs, switching nodes and high-current paths, clocks, nets ruled by the routing brief, the rest; planes and pours last, then stitching.
  Check: tool: pcb_autoroute, automated: yes
