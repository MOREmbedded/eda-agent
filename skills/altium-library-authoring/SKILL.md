---
name: altium-library-authoring
description: Generic, client-independent lessons for building Altium library parts (SchLib symbols, PcbLib footprints, 3D models, A365 components) with the eda-agent MCP tools - tool gotchas, working recipes and checks. Read before creating or editing any symbol, footprint, 3D body or managed component, in ANY workspace; the workspace's own skill (under <workspace>\.eda-agent\skills) then adds that client's house rules.
metadata:
  category: library
  scope: generic
  applies_to: symbol, footprint, model3d, component, a365-item
  backends: altium
  tags: a365, symbols, footprints, 3d
---

# Altium library authoring with eda-agent (generic)

Scope: how the tools and Altium behave. No client conventions here; those live in the
workspace skill at `<workspace>\.eda-agent\skills\`. Where the two differ, the workspace rule wins.

## Rules

The binding rules for this skill are in [RULES.md](RULES.md), generated from
`rules.yaml`. Read them before starting. A workspace's own rules (under
`<workspace>\.eda-agent\skills`) replace a generic rule with the same id;
`eda-agent skills rules --workspace <ws> --category <c>` lists the merged set.

## Where things live (same in every workspace)
- Generic skills: the eda-agent checkout's `skills` folder (one source, linked into every workspace, never copied).
- Client skills: `<workspace>\.eda-agent\skills`. Working data: `<workspace>\.eda`.
- Nothing goes on the system drive. The Altium tool `lib_generate_ipc_batch` leaves a STEP copy in the user's Temp folder: delete it.

## The fast path, one call per step

| Step | Call | Instead of |
| --- | --- | --- |
| 1. Is it there already, what to copy | `lib_plan_part`, `lib_plan_batch` | searching the library word by word |
| 2. Pin list | `part_get_pinout` | reading a PDF table |
| 3. New item in a `__Draft` folder | `altium365_create_draft_from_file` | clicking through Explorer |
| 4. Open, with units, grids, hidden pins | `lib_open_library` (every library in one call) | `sch_set_units`, `obj_set_grid`, `pcb_set_grids` |
| 5. House markings | `lib_finish_footprint`, `lib_finish_symbol` | texts, arcs and regions one at a time |
| 6. Check | `lib_verify_item`, then `lib_check_rules` | reading objects back by hand |
| 7. Before the user saves | `lib_presave_check`: READY or BLOCKED | "all OK" from memory |

Changing an existing item: `altium365_where_used` first, for all items at once, and `lib_presave_baseline`
right after opening it from the server. Hand over for Save to Server only what `lib_presave_check` calls READY,
and quote its verdict.

## Before creating anything in Altium
- Load the rules first: `lib_get_rules` with the object kind (symbol, footprint, model3d, a365-item). Altium edit tools
  refuse their first call until they are loaded. Before handing an item over, answer every MUST rule with `lib_check_rules`.
- Check the library first (the workspace's library database / A365 search): MPN, family, package. Reuse, never duplicate.
- A365 opens every item with its own defaults: `lib_open_library` first, then draw. The values are the profile's
  (`document_settings.json`: `symbol_*`, `footprint_*`).
- A new A365 footprint item has only Mechanical1: define the layer set (`lib_set_mech_layers`, library focused) before drawing.

## Altium SchLib
- Pin `Orientation` is an enum 0..3 (0 right, 1 up, 2 left, 3 down), NOT degrees. Writing 270 corrupts the symbol.
- Pin `Location` is the body-side root; `ConnectionX/Y` is the electrical end. `PinLength=300` via obj_modify.
- `obj_modify`/`obj_query`/`obj_delete` with scope `lib_component:NAME@N` reach objects of ALL parts: always filter by
  `OwnerPartId`, `Location`, `Orientation` or `Name~pattern`. `@1` can fail ("part 1 cannot be reached"): use another N.
- `obj_modify ePin` with `set` as a dict handles '=' inside texts (Description, DefinedFunctions "A;B").
- `lib_add_symbol_rectangle` draws opaque bodies; set `Transparent=true` afterwards if the house style wants it. Unfilled
  group boxes: `fill_color -1, is_solid false`, `owner_part_id`, `grid` 50.
- `lib_add_symbol_text`: per-text `font_name`, `font_size`, `rotation` (0/90/180/270), `owner_part_id`; colour afterwards with
  obj_modify eLabel `Color=`. Rotated text (270) reads top-down from its Location; a second line goes 100 mil to the LEFT.
- Images: `obj_create object_type=image, container=component`, properties
  `Location.X|Location.Y|Corner.X|Corner.Y|FileName|EmbedImage=true|KeepAspect=true|OwnerPartId=n`. PNG alpha is rendered:
  prepare a transparent PNG, never a white box.
- `lib_set_active_part` does not redraw. To look at a part: click its row in the SCH Library panel twice (app_ui canvas),
  then `obj_zoom point` + `app_screenshot`. Look at every part after editing.
- `lib_create_symbol_in_parts` on an Explorer-created symbol makes NAME_1 beside the empty NAME: save, delete the empty one
  (by index), rename NAME_1.
- No-connect mark on a pin (Properties > Symbols > Outside = "Not Logic Connection", an X at the pin root):
  `obj_modify ePin`, filter `Designator=..`, set `Symbol_Outer=6`. There is no separate checkbox.
- Hide a pin name: `obj_modify ePin` set `ShowName=false`. With Show Hidden Pins on, the library editor still draws it;
  it is hidden on the sheet.
- `lib_add_symbol_rectangle` can come back with Location and Corner swapped: set both, then read them back.
- The grids are written at once, but the status bar shows them only after the next redraw. "Show Comment/Designator" in
  Tools|Document Options cannot be set by a script: click the label, verify by screenshot.

## Altium PcbLib
- `.Designator` text: Text type STRING, never Frame. A Frame's Location is its lower-left corner, so it never reads 0,0. The x, y the tools read are the text's corner: a right one 1 mm high reads -4.998, -0.333 mm. Never move it because of that: `anchor_x`, `anchor_y` are its Location, and `justified` must be true.
  `lib_add_footprint_text(justification="center", frame_width=...)` makes a Frame: convert it and read it back.
- Silkscreen check on every footprint created or touched, existing ones included: read TopOverlay and BottomOverlay back;
  no track, arc or region on a pad or inside its mask clearance. Corner triangles and fills left by a wizard or an older
  footprint are the usual leftover.
- Two texts on the same spot: a click picks only the top one; move one aside, fix, move back.
- `pcb_get_mech_layer_names` does not work on a PcbLib; `lib_count_layer_objects` shows occupied layers.
- Component Rule Check: `lib_check_pcblib` (or `obj_run_process PCB:ComponentRuleCheck`). "duplicate primitives/pads" on a
  segmented EPAD or paste-window grid is a false positive.
- Passing a `library_path` that no longer exists (VaultEditCache folders change after a server save) can leave a phantom
  empty document. Get the path from `app_list_documents` first; never save a phantom.
- Board tools aimed at a library can act on another open board: `app_set_active_document` on the library first.

## Altium 3D models
- Order: ready model (A365, existing footprint, maker's STEP) -> Altium IPC wizard STEP via `lib_generate_ipc_batch`
  (`lib_ipc_batch_template` gives the CSV columns) -> never hand-built boxes.
- BGA is the exception to the wizard STEP: it draws every ball as a 0.60 mm sphere at z 0 to 0.60 whatever b and A1 are.
  Without a maker's STEP use `lib_create_3d_model` with substrate and mold boxes, a pin-1 dot and
  `terminals {"kind": "ball", "height": A1, "diameter": b}`. Before linking, read one ball's bounding box: b wide, A1 high.
- `lib_create_3d_model` reads `terminals` in the session unit and the solids in mm: call `length_units("mm")` first,
  otherwise a 0.4 ball becomes 0.4 mil.
- Link with `lib_link_3d_model` + `lib_set_3d_body`; Override Color off so STEP colours show; check in 3D.

## Altium 365 component editor (UI, no API route)
- Type combo: click the combo body, not "..." (opens Preferences).
- Template transition None -> any template (answer No) -> None unlocks Id/Folder and leaves the component unbound.
- Add Symbol/Footprint dropdown: Existing... is the 3rd row; the search field drops characters, type in pieces.
- Delete a parameter: click the row icon, then trash. Batched clicks get lost: screenshot after each step.
- Never type an Item ID; never Save to Server unless the user says so.

## Working discipline
- After every edit that matters: read it back or screenshot it, and say plainly what was not looked at.
- A refused tool check (Config tab) is never bypassed by another route; only the user switches checks.
- Never move or resize the user's Altium panels or windows.
- Google Sheets typing: "\t" inside typed text does not change cell; send a Tab key per cell. Numeric MPNs need a leading apostrophe.
