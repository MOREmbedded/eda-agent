<!-- Generated from rules.yaml by `eda-agent skills render`. Edit rules.yaml, not this file. -->

# Rules: part-docs

Each rule has a stable id. Query them with `eda-agent skills rules --category <c> --applies-to <a>`.

## research

- **MUST** `research.cite-source` (datasheet; backend: Altium, EasyEDA, Kicad): Every device fact is cited from the manufacturer document - URL, revision and page number. Never fabricate a value.

- **MUST** `research.fetch-yourself` (datasheet; backend: Altium, EasyEDA, Kicad): Fetch datasheets, package drawings and STEP models yourself; never ask the person to download, click, save or sign in. The one exception is Ultra Librarian (rule research.ultra-librarian-click).

- **MUST** `research.files-in-workspace` (datasheet; backend: Altium, EasyEDA, Kicad): Documents, temp files and the browser profile stay in the design workspace's .eda folder, never on the system drive.

- **MUST** `research.no-captcha` (datasheet; backend: Altium, EasyEDA, Kicad): Normal browser fetching only. No captcha solving, no forged browser identity, no sign-in on the person's behalf.

- **MUST** `research.ultra-librarian-click` (datasheet, model3d; backend: Altium, EasyEDA, Kicad): Never search or download from Ultra Librarian automatically; its terms forbid robots. When the manufacturer's model is only there, open it for the person with part_ul_open (eda-agent ul MPN), they click Download, and part_ul_pickup files the ZIP. Use its STEP model; UL symbols and footprints are a reference only, checked against the datasheet.

- **SHOULD** `research.package-code-match` (datasheet; backend: Altium, EasyEDA, Kicad): When a part comes in several packages, use the drawing whose package code matches the orderable MPN.
