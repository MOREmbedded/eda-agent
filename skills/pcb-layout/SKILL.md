---
name: pcb-layout
description: Generic placement and routing strategy for PCB layout with eda-agent - floorplan first, blocks round their ICs, reuse of a reference design's layout, routing order, fan-out, return paths and when to let the autorouter work. Read before placing parts or routing a board, in any workspace; the workspace's own skill adds the client's house rules.
metadata:
  category: pcb
  scope: generic
  applies_to: pcb
  backends: altium
  tags: placement, routing, floorplan, fanout, decoupling, reference-design
---

# PCB layout strategy (generic)

The binding rules are in [RULES.md](RULES.md), generated from `rules.yaml`.
A workspace rule with the same id replaces the generic one.

## Placement, in this order

1. **Fixed skeleton.** Board outline, mounting holes, connectors and
   anything the enclosure decides. Lock them.
2. **Reference layout first.** When the vendor's reference design ships a
   PCB, copy each block's relative positions (decoupling, crystal,
   regulator hot loop, RF chain) instead of inventing them. Vendor layouts
   are already validated; the placer only legalises round them.
3. **Floorplan by blocks.** In Altium, `pcb_autoplace` with the blocks strategy
   infers each sub-circuit (an IC with its decoupling and pull-ups, a
   connector with its line parts) and places the blocks in signal-flow
   order round the fixed parts. Analog and RF away from switching and
   digital.
4. **Critical parts by hand rules**, then audit with `pcb_layout_audit` (Altium):
   decoupling, crystals, switch-mode hot loops, RF lines.

## Routing, in this order

Fan-out of BGAs and fine-pitch parts, differential pairs, switching nodes
and high-current paths, clocks, then the nets the routing brief rules,
then the rest; planes and pours last, then stitching. In Altium, `pcb_autoroute`
works in exactly these rounds and stops after each for review: write the
brief first (which nets are pairs, clocks, high current), because a
router that is not told that D+ and D- are a pair routes them apart.

## Research behind this

The 2026 benchmarks (PCB Gym, PCBWorld, PCBRouteAgent) agree that a
language model placing or routing by itself fails on real boards (32% fully
routed in PCB Gym, 0% on PCBWorld's larger split); the model plans and
reviews, a deterministic engine lays copper. That is how eda-agent works.
