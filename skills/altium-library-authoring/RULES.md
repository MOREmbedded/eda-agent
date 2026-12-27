<!-- Generated from rules.yaml by `eda-agent skills render`. Edit rules.yaml, not this file. -->

# Rules: altium-library-authoring

Each rule has a stable id. Query them with `eda-agent skills rules --category <c> --applies-to <a>`.

## a365

- **MUST** `a365.auto-item-id` (a365-item; backend: Altium): Never type an Item ID or a custom revision name; new items take the automatic number. Own names go only in Name and Description.

- **MUST** `a365.no-local-save` (a365-item; backend: Altium): Never do a local save on an item opened from the server. Leave edits unsaved for the user's check and Save to Server.
  Why: A local save clears the modified flag; Altium then closes without the Save to Server prompt and deletes the edit-cache copy, losing the work.

- **MUST** `a365.user-releases` (a365-item; backend: Altium): Never Save to Server or release an item unless the user says so; the user checks, then releases with a comment.

- **SHOULD** `a365.crash-copies` (a365-item; backend: Altium): To guard unsaved edits on server items, rely on Altium's Auto Save and `eda-agent edit-backup` (copies kept outside Altium), never on a local save. After a crash, `eda-agent edit-backup list ITEM` finds the copies and `restore` copies one out to open beside the item; never write into Altium's edit cache.
  Why: Unsaved edits exist only in Altium's memory; Auto Save writes a copy without clearing the modified flag, and the edit cache holds only the copy from the open.

- **SHOULD** `a365.options-before-drawing` (a365-item; backend: Altium): A365 opens every item with its own defaults; set document options (units, grids, visibility) before drawing.

## components-search

- **MUST** `library.no-duplicates` (symbol, footprint, model3d, component; backend: Altium): Search the library (database, A365 search or the exported item lists) for the MPN, family and package before creating any item. Reuse, never duplicate.

- **MUST** `library.plan-first` (symbol, footprint, component, a365-item; backend: Altium): Before making a new item, call lib_plan_part (lib_plan_batch for a list). It finds a part that exists already, or the closest one to copy from with the folder, name and description to use. Tools that make a new item refuse until it was called.
  Why: Most new parts have a sibling in the library; a part started from it needs a fraction of the drawing and none of the rework.
  Check: tool: lib_plan_part, automated: yes

## library

- **MUST** `footprint.designator-string` (footprint; backend: Altium): The .Designator text is of type String, never Frame, with Justification center/center (both buttons in Properties), centred on the footprint origin, its Location reading exactly 0,0, and there is exactly one. Only lib_verify_item can pass this rule: a typed "pass" does not count, and lib_add_footprint_text refuses any other .Designator and reads it back.
  Why: A Frame's Location is its lower-left corner, so it never reads 0,0; the footprint text tool has created Frames before. A String at 0,0 that is left-bottom justified still reads 0,0 and was handed over that way three times with the rule self-certified as passed. Altium's API gives the text's lower-left corner as x, y (-4.998, -0.333 mm for a right one 1 mm high); the Location is anchor_x, anchor_y, and it counts only with justified true. A text with justified false is left-bottom whatever its justification number says.
  Check: how: lib_verify_item reads text type, justification and Location back: None, automated: yes
  Values: text_kind=string, x_mm=0, y_mm=0, justification=center

- **MUST** `footprint.layer-set-first` (footprint, a365-item; backend: Altium): A new Altium 365 footprint item has only Mechanical 1; define the layer set before drawing.

- **MUST** `footprint.peg-variants-separate` (footprint; backend: Altium): Variants with and without mounting or locating pegs always get separate footprints; a footprint never carries holes the part does not use.

- **MUST** `footprint.silk-not-on-pads` (footprint; backend: Altium): Silkscreen never overlaps pads. On BGA packages use only the pin-1 dot, no outline over the ball field.

- **MUST** `library.finish-recipe` (symbol, footprint; backend: Altium): Put the house markings on with lib_finish_footprint or lib_finish_symbol, copied from a reviewed reference item (dry run first), not one text, arc and region at a time. Do by hand only the steps it reports as manual.
  Check: tool: lib_finish_footprint, lib_finish_symbol, automated: no

- **MUST** `library.open-in-one-call` (symbol, footprint, a365-item; backend: Altium): Open every library with lib_open_library (all of them in one call), a re-open and an item opened from the server included. It sets the profile's units, grids and hidden pins, reads them back, and lists the options left to tick by hand. Do not set units and grids one tool at a time.

- **MUST** `model3d.bga-balls-spheres` (model3d; backend: Altium): BGA balls are real spheres; every 3D dimension is checked against the package drawing before the model is shown.

- **MUST** `model3d.bga-no-wizard-step` (model3d; backend: Altium): Never link an IPC-wizard STEP to a BGA; use the maker's model or a model with real spherical balls checked against the drawing.

- **MUST** `model3d.linked` (model3d, footprint; backend: Altium): Every footprint has its 3D model linked and placed (height and orientation checked in 3D view).

- **MUST** `model3d.source-order` (model3d; backend: Altium): Use a ready model first (existing library, the maker's STEP), then the Altium IPC wizard STEP. Never hand-built boxy bodies.

- **MUST** `model3d.units-before-create` (model3d; backend: Altium): The 3D model tool reads terminal dimensions in the session unit; set the unit to mm before creating a model.

- **MUST** `symbol.consistent-primitives` (symbol; backend: Altium): Drawn primitives such as amplifier triangles and capacitors have the same size in every symbol; layout and spacing are symmetric; a pin lead extends one grid step beyond a drawn capacitor. Never resize the whole symbol body to achieve this.
  Why: Symbols must match each other; a resized body breaks every sheet that uses it.

- **MUST** `symbol.filter-by-part` (symbol; backend: Altium): Object edits scoped to a library component reach the objects of ALL its parts; always filter by OwnerPartId, Location, Orientation or a name pattern.

- **MUST** `symbol.nc-pin-not-logic` (symbol; backend: Altium): Every NC pin gets Symbols > Outside = "Not Logic Connection".

- **MUST** `symbol.nc-variant-pin-keeps-function` (symbol; backend: Altium): A pin that is NC only in some variants (for example RESET#/NC) keeps its function name and electrical type; it gets no no-connect mark.

- **MUST** `symbol.pin-orientation-enum` (symbol; backend: Altium): Pin Orientation is an enum 0..3 (0 right, 1 up, 2 left, 3 down), not degrees.
  Why: Writing 270 corrupts the symbol.

- **MUST** `symbol.pinout-from-source` (symbol; backend: Altium): Take the pin list from part_get_pinout where the maker publishes one (STM32, an AMD/Xilinx package file, BSDL, a CSV), and give its pin_table to lib_verify_item. Read a datasheet table only for a part that has none, and answer n/a with that.
  Why: Reading hundreds of pins out of a PDF is slow and is where wrong pins come from.
  Check: tool: part_get_pinout, automated: no

- **MUST** `symbol.pins-on-grid` (symbol; backend: Altium): Every pin's electrical end lies on the schematic snap grid.
  Why: An off-grid pin end does not connect to wires drawn on grid.
  Values: grid_mil=100

- **SHOULD** `footprint.mm-on-grid` (footprint; backend: Altium): Footprints are drawn in millimetres with every object on grid.

- **SHOULD** `footprint.pin1-assembly-marker` (footprint; backend: Altium): The assembly layer carries a pin-1 marker; its size is the same across the library unless the package is too small. The workspace sets layer and sizes.

- **SHOULD** `footprint.silk-pin1-dot` (footprint; backend: Altium): The silkscreen pin-1 dot uses one of the library's standard sizes and sits clear of every pad. The workspace sets the sizes.

- **SHOULD** `model3d.native-colours` (model3d; backend: Altium): Override Color is off so the STEP colours show; check the model in 3D view.

- **SHOULD** `symbol.images-embedded-transparent` (symbol; backend: Altium): Images on symbols (logos) are transparent PNGs, always embedded; never a white box.

- **SHOULD** `symbol.multipart-equal-width` (symbol; backend: Altium): All parts of a multi-part symbol have the same body width.

- **SHOULD** `symbol.pin-description` (symbol; backend: Altium): Every pin carries its full datasheet description, not only its name.

- **SHOULD** `symbol.rectangle-read-back` (symbol; backend: Altium): A rectangle can come back with Location and Corner swapped; set both corners explicitly and read the rectangle back.

- **INFO** `symbol.hidden-pin-names-visible` (symbol; backend: Altium): With Show Hidden Pins on, hidden pin names are still drawn; judge the symbol with it off.

## review

- **MUST** `footprint.no-overlaps` (footprint; backend: Altium): Copper of two different pads never overlaps on a layer they share, and no pad is a copy of another one. Pads of one name may overlap (an odd pad built from several).
  Check: tool: lib_presave_check, lib_verify_item, automated: yes

- **MUST** `footprint.used-pads-unchanged` (footprint; backend: Altium): Every pad keeps its place, size, shape, rotation, hole and layer from the server copy, unless altium365_where_used finds the footprint in no project or release. The server copy is the baseline lib_presave_baseline took right after opening it.
  Check: tool: lib_presave_baseline, lib_presave_check, automated: yes

- **MUST** `library.presave-check` (symbol, footprint, a365-item; backend: Altium): Take lib_presave_baseline right after opening an existing item from the server. Before telling the user an item is ready for Save to Server, run lib_presave_check on it and quote its verdict. Hand over only a READY item; for a BLOCKED one fix the blockers or report them, never call it ready.
  Why: Items with overlapping pins and unchecked usage reached the user as "all OK".
  Check: tool: lib_presave_check, automated: yes

- **MUST** `library.used-means-every-project` (symbol, footprint, component; backend: Altium): Before moving, renaming or removing a pin of an existing symbol, a pad of an existing footprint, or calling an item unused, ask altium365_where_used. It covers every project and release of the workspace and says what it could not read. An item in use keeps its pin and pad positions. Never conclude from the projects on this disk.
  Why: A moved pin breaks every sheet that uses the symbol at its next update.
  Check: tool: altium365_where_used, automated: no

- **MUST** `library.verify-everything-touched` (symbol, footprint, model3d, component; backend: Altium): On any library item touched, even for a graphics-only edit, verify all pins and their definitions against the datasheet, the footprint against the drawing and the 3D model before handing it over.

- **MUST** `symbol.no-overlaps` (symbol; backend: Altium): In each part (part zero counts in every part) no two pins end at the same point, touch, cross or sit closer than the pin pitch side by side; no pin end is inside a rectangle and no text sits on a pin. Only lib_presave_check or lib_verify_item can pass this rule.
  Why: Overlapping pins in a two-part symbol were handed over as checked (2026-12-23).
  Check: tool: lib_presave_check, lib_verify_item, automated: yes
  Values: min_pitch_mil=100

- **MUST** `symbol.pins-match-table` (symbol; backend: Altium): Pin numbers, names and electrical types match the datasheet pin table (or ball map) one for one; no pin missing or extra.

- **MUST** `symbol.used-pins-unchanged` (symbol; backend: Altium): Every pin keeps the position, side, length, part and hidden state it has in the server copy, unless altium365_where_used finds the symbol in no project or release. Only lib_presave_check can pass this rule: it fetches the released revision and asks where-used itself.
  Why: A moved pin breaks every sheet that uses the symbol at its next update.
  Check: tool: lib_presave_check, automated: yes

- **SHOULD** `footprint.rule-check` (footprint; backend: Altium): Run the Component Rule Check after every footprint edit. "Duplicate primitives/pads" on a segmented exposed pad or paste-window grid is a false positive.
  Check: tool: lib_check_pcblib, automated: yes

## workflow

- **MUST** `workflow.no-check-bypass` (any; backend: Altium): A tool check the user configured is never bypassed by another route; only the user switches checks off.

- **MUST** `workflow.no-live-trial-and-error` (any; backend: Altium): No trial-and-error probing in the user's live editor. Work offline; at most one announced, guarded and logged live run.
  Why: Error dialogs land on the user's screen while they work.

- **MUST** `workflow.no-system-drive` (any; backend: Altium, EasyEDA, Kicad): Nothing goes on the system drive - documents, temp files, STEP copies (the IPC batch leaves one in Temp; delete it).

- **MUST** `workflow.no-window-moves` (any; backend: Altium): Never move or resize the user's Altium panels or windows.

- **MUST** `workflow.read-back` (any; backend: Altium): After every edit that matters, read it back or screenshot it, and say plainly what was not looked at.
