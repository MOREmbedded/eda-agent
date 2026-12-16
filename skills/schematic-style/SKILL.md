---
name: schematic-style
description: Generic schematic drawing and reference-design porting strategy for eda-agent - signal flow, power and ground placement, sheet structure, decoupling next to its pin, and how to port a vendor reference design onto your own library (match the BOM, create only the misses, keep the vendor's nets and sheets). Read before drawing or redrawing a schematic, in any workspace.
metadata:
  category: schematic
  scope: generic
  applies_to: schematic, bom
  backends: altium
  tags: schematic, readability, reference-design, bom
---

# Schematic style and reference-design porting (generic)

The binding rules are in [RULES.md](RULES.md), generated from `rules.yaml`.
A workspace rule with the same id replaces the generic one.

## Drawing

In Altium, plan the sheet as a DesignPlan, draw it from a hand template
(`sch_preview_template`, then `sch_draw_template`), check it with
`design_audit_schematic`. One function per sheet; the top sheet is a block
diagram of sheet symbols.

## Porting a vendor reference design

1. Read the reference into a plan: native Altium files through the bridge,
   KiCad through the KiCad reader, other tools through Altium's Import
   Wizard, a PDF by transcription with the page cited per part
   (`design_session_start` with mode `reference_redraw`).
2. Match the BOM with `altium365_match_bom` against the managed library.
   `exact` and `packaging` are the same part; `generic` is a substitution
   and goes to the user as one batch; `reuse_models` and `create` go to the
   part planner. Never create a part the matcher found.
3. Draw with the vendor's sheet split, net names and designators kept, so a
   reviewer can lay the two side by side.
