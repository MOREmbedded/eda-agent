# SPDX-License-Identifier: Apache-2.0
"""Build Altium component library files (``.CmpLib``) for many components
at once, offline.

Altium keeps every component edit, single or batch, in a ``.CmpLib`` XML
file: the set's parameter and model columns, the model links (symbol,
footprint, datasheet revisions by GUID), a folder tree, and one
``TComponentDefinition`` per component. Opened in Altium, such a file is the
Batch Component Editor grid, and one Save to Server creates or revises every
component in it.

This module writes such a file from a table of rows, taking everything it
cannot know offline (template, component type, lifecycle and naming GUIDs,
which parameter and footprint columns exist) from a REFERENCE file: a
component of the same template that Altium already wrote, such as a sibling
part opened for edit (its copy sits in Altium's VaultEditCache). Symbol,
footprint and folder GUIDs come from the scanned library database
(``a365_symbols.json``, ``a365_footprints.json``, ``a365_folders.json``,
``a365_components.json``).

It also reads a ``.CmpLib`` back into rows, so a batch of existing
components can be reviewed and changed as a table.
"""
from __future__ import annotations

import copy
import csv
import json
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

#: Row keys that are not parameters.
ROW_KEYS = frozenset({"cmp", "folder", "symbol", "footprints", "footprint",
                      "type_guid", "note"})
_REV = re.compile(r"^(?P<base>[A-Z0-9]+-\d+)(?:-(?P<rev>\d+))?$", re.I)
_TRAILER = ("ReservationResult", "PartChoiceDatas", "PartChoiceListChanged",
            "OriginalPartChoiceDatas", "OriginalPartChoiceListLoaded",
            "CanChangePartChoices", "RelatedComponents")


class CmpLibError(ValueError):
    """A row or the reference cannot make a valid component set."""


# ---------------------------------------------------------------- library db

def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None


def _as_list(raw: Any) -> list:
    if raw is None:
        return []
    if isinstance(raw, dict):
        for key in ("items", "components", "symbols", "footprints", "folders"):
            if isinstance(raw.get(key), list):
                return raw[key]
        return list(raw.values())
    return list(raw)


def split_revision(name: str) -> tuple[str, Optional[int]]:
    """``SYM-000118-3`` -> (``SYM-000118``, 3); ``SYM-000118`` -> (.., None)."""
    match = _REV.match(name.strip())
    if not match:
        return name.strip(), None
    rev = match.group("rev")
    return match.group("base").upper(), int(rev) if rev else None


def _hrid(value: str) -> str:
    """Accept short numbers too: ``SYM-52`` -> ``SYM-000052``,
    ``CMP-22`` -> ``CMP-00000022``, keeping a revision suffix."""
    text = value.strip().upper()
    match = re.match(r"^(SYM|PCC|CMP)-(\d+)(?:-(\d+))?$", text)
    if not match:
        return text
    kind, number, rev = match.groups()
    width = 8 if kind == "CMP" else 6
    if len(number) > width:     # already long and revision-less
        return text
    out = f"{kind}-{int(number):0{width}d}"
    return f"{out}-{rev}" if rev else out


@dataclass
class LibraryIndex:
    """Revisions by item number, and folders by path, from a scan."""
    models: dict[str, dict[int, dict]] = field(default_factory=dict)
    components: dict[str, dict[int, dict]] = field(default_factory=dict)
    folders: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, db: str | Path) -> "LibraryIndex":
        db = Path(db)
        index = cls()
        for name in ("a365_symbols.json", "a365_footprints.json"):
            for item in _as_list(_load_json(db / name)):
                base, rev = split_revision(str(item.get("name", "")))
                if rev is not None:
                    index.models.setdefault(base, {})[rev] = item
        for item in _as_list(_load_json(db / "a365_components.json")):
            base, rev = split_revision(str(item.get("name", "")))
            if rev is not None:
                index.components.setdefault(base, {})[rev] = item
        for item in _as_list(_load_json(db / "a365_folders.json")):
            path = str(item.get("path", "")).strip("/")
            if path and item.get("folderId"):
                index.folders[_folder_key(path)] = str(item["folderId"]).upper()
        if not index.models:
            raise CmpLibError(f"no a365_symbols.json / a365_footprints.json in {db}")
        return index

    def model(self, name: str) -> tuple[str, int, dict]:
        """The revision a link should point at: the one named, else the
        latest. Returns (base number, revision, scanned item)."""
        base, rev = split_revision(_hrid(name))
        revisions = self.models.get(base)
        if not revisions:
            raise CmpLibError(f"{name}: not in the scanned library (rescan after saving it?)")
        if rev is None:
            rev = max(revisions)
        if rev not in revisions:
            raise CmpLibError(f"{name}: no revision {rev} (have {sorted(revisions)})")
        return base, rev, revisions[rev]

    def component(self, name: str) -> tuple[str, int, dict]:
        base, rev = split_revision(_hrid(name))
        revisions = self.components.get(base)
        if not revisions:
            raise CmpLibError(f"{name}: component not in the scanned library")
        rev = max(revisions) if rev is None else rev
        if rev not in revisions:
            raise CmpLibError(f"{name}: no revision {rev}")
        return base, rev, revisions[rev]

    def folder_guid(self, path: str) -> Optional[str]:
        return self.folders.get(_folder_key(path))


def _folder_key(path: str) -> str:
    return "/".join(p.strip().lower() for p in re.split(r"[\\/]", path) if p.strip())


def _folder_parts(path: str) -> list[str]:
    return [p.strip() for p in re.split(r"[\\/]", path) if p.strip()]


# ------------------------------------------------------------------ reference

@dataclass
class Reference:
    """What a reference file says about its component set."""
    root: ET.Element
    parameters: dict[str, str]           # parameter name -> required-parameter id
    required: set[str]                   # names that must have a value
    readonly: set[str]
    symbol_slots: list[str]              # required-model ids, SCHLIB
    footprint_slots: list[str]           # required-model ids, PCBLIB, in order
    type_guid: str
    vault_guid: str


def _text(el: Optional[ET.Element], tag: str, default: str = "") -> str:
    if el is None:
        return default
    found = el.find(tag)
    return (found.text or "").strip() if found is not None and found.text else default


def read_reference(path: str | Path) -> Reference:
    try:
        root = ET.parse(str(path)).getroot()
    except (ET.ParseError, OSError) as exc:
        raise CmpLibError(f"{path}: not a readable .CmpLib ({exc})") from exc
    if root.tag != "TComponentSet":
        raise CmpLibError(f"{path}: not a component set (root is {root.tag})")
    params: dict[str, str] = {}
    required: set[str] = set()
    readonly: set[str] = set()
    for rp in root.iterfind("RequiredParameters/TRequiredParameter"):
        name = _text(rp, "HRID")
        if not name:
            continue
        params[name] = rp.get("id", "")
        if _text(rp, "IsRequired") == "true":
            required.add(name)
        if _text(rp, "IsReadOnly") == "true":
            readonly.add(name)
    symbols: list[str] = []
    footprints: list[str] = []
    for rm in root.iterfind("RequiredModels/TRequiredModel"):
        kind = _text(rm, "ModelKind")
        if kind == "SCHLIB":
            symbols.append(rm.get("id", ""))
        elif kind == "PCBLIB":
            footprints.append(rm.get("id", ""))
    type_guid = _text(root.find("RequiredComponentTypes"), "DefaultValue")
    if not type_guid:
        first = root.find(".//TComponentDefinition/ComponentTypes/Value")
        type_guid = (first.text or "").strip() if first is not None else ""
    return Reference(root=root, parameters=params, required=required, readonly=readonly,
                     symbol_slots=symbols, footprint_slots=footprints,
                     type_guid=type_guid, vault_guid=_text(root, "VaultGUID"))


# ---------------------------------------------------------------------- build

class _Ids:
    def __init__(self, root: ET.Element):
        used = [int(e.get("id")) for e in root.iter() if (e.get("id") or "").isdigit()]
        self.next = max(used, default=0) + 1

    def take(self) -> str:
        value = str(self.next)
        self.next += 1
        return value


def _sub(parent: ET.Element, tag: str, text: Optional[str] = None, **attrs) -> ET.Element:
    el = ET.SubElement(parent, tag, attrs)
    if text is not None:
        el.text = text
    return el


def _footprint_list(row: dict) -> list[str]:
    raw = row.get("footprints", row.get("footprint", ""))
    if isinstance(raw, str):
        raw = [p for p in re.split(r"[;,\s]+", raw) if p]
    return [str(p) for p in raw]


def _params_of(row: dict) -> dict[str, str]:
    out = {k: v for k, v in (row.get("parameters") or {}).items()}
    for key, value in row.items():
        if key not in ROW_KEYS and key != "parameters":
            out[key] = value
    return {str(k): "" if v is None else str(v) for k, v in out.items()}


def build_component_set(reference: str | Path, rows: list[dict], db: str | Path, *,
                        index: Optional[LibraryIndex] = None) -> tuple[str, dict]:
    """Make the text of a ``.CmpLib`` with one definition per row.

    A row: ``folder`` (A365 path, e.g. ``Components/Integrated Circuit/
    Power Supply/LDO``), ``symbol`` (``SYM-000052``, latest revision unless
    one is named), ``footprints`` (list or ``;``-separated; first is the
    default, one per footprint column of the reference), ``cmp`` (an
    existing ``CMP-...`` to revise, else a new component), and parameter
    values by name (or under ``parameters``). Parameter names must be
    columns of the reference (its template); a value left out stays empty,
    and for an existing component its current value is NOT kept: give it.

    Returns (xml text, summary). Raises CmpLibError listing every problem.
    """
    ref = read_reference(reference)
    index = index or LibraryIndex.load(db)
    root = copy.deepcopy(ref.root)
    ids = _Ids(root)
    problems: list[str] = []
    if not rows:
        raise CmpLibError("no rows")

    links = root.find("ModelLinks")
    if links is None:
        links = _sub(root, "ModelLinks")
    links.clear()
    link_ids: dict[tuple[str, str], str] = {}

    def link(name: str, kind: str) -> Optional[str]:
        try:
            base, rev, item = index.model(name)
        except CmpLibError as exc:
            problems.append(str(exc))
            return None
        key = (kind, f"{base}-{rev}")
        if key in link_ids:
            return link_ids[key]
        lid = ids.take()
        el = _sub(links, "TModelLink", id=lid)
        _sub(el, "HRID", f"{base}-{rev}")
        _sub(el, "VaultGUID", ref.vault_guid)
        _sub(el, "ItemGUID", str(item.get("itemInternalId", "")).upper())
        _sub(el, "ModelKind", kind)
        _sub(el, "ModelModified", "false")
        _sub(el, "RevisionGUID", str(item.get("revisionInternalId", "")).upper())
        _sub(el, "FromTemplate", "false")
        folder = (item.get("folder") or {}).get("path", "") if isinstance(
            item.get("folder"), dict) else str(item.get("folder") or "")
        guid = index.folder_guid(folder) if folder else None
        if guid:
            _sub(el, "FolderGUID", guid)
        link_ids[key] = lid
        return lid

    top = root.find("TopGroup")
    if top is None:
        raise CmpLibError("reference has no TopGroup")
    groups_el = top.find("Groups")
    if groups_el is None:
        groups_el = _sub(top, "Groups")
    groups_el.clear()
    top_defs = top.find("ComponentDefinitions")
    if top_defs is not None:
        top_defs.clear()
    groups: dict[str, ET.Element] = {}

    def group(path: str) -> ET.Element:
        parts = _folder_parts(path)
        if not parts:
            raise CmpLibError("a row has no folder")
        parent, parent_id, so_far = groups_el, top.get("id", ""), []
        node = None
        for part in parts:
            so_far.append(part)
            key = _folder_key("/".join(so_far))
            node = groups.get(key)
            if node is None:
                gid = ids.take()
                node = _sub(parent, "TGroup", id=gid, StateIndex="2", Collapsed="false")
                _sub(node, "HRID", part)
                guid = index.folder_guid("/".join(so_far))
                if guid and len(so_far) == len(parts):
                    _sub(node, "GUID", guid)
                _sub(node, "ParentGroup", href=f"#{parent_id}")
                for tag in ("Parameters", "ModelChoices", "ComponentTypes"):
                    _sub(node, tag)
                _sub(node, "ComponentSet", href="#0")
                _sub(node, "Groups")
                _sub(node, "ComponentDefinitions")
                _sub(node, "Path", "\\".join(so_far))
                _sub(node, "IsDefaultGroup", "false")
                groups[key] = node
            parent, parent_id = node.find("Groups"), node.get("id")
        if index.folder_guid(path) is None:
            problems.append(f"folder {path!r} is not in the scanned library")
        return node

    summary_rows = []
    for number, row in enumerate(rows, 1):
        label = row.get("Comment") or row.get("Manufacturer Part Number") or row.get("cmp") \
            or f"row {number}"
        params = _params_of(row)
        unknown = sorted(set(params) - set(ref.parameters))
        if unknown:
            problems.append(f"{label}: parameters not in the reference/template: "
                            + ", ".join(unknown))
        missing = sorted(n for n in ref.required if not params.get(n, "").strip())
        if missing:
            problems.append(f"{label}: required parameters empty: " + ", ".join(missing))
        footprints = _footprint_list(row)
        if len(footprints) > len(ref.footprint_slots):
            problems.append(f"{label}: {len(footprints)} footprints but the reference has "
                            f"{len(ref.footprint_slots)} footprint column(s); use a "
                            "reference component with as many footprints")
        if not row.get("symbol") and ref.symbol_slots:
            problems.append(f"{label}: no symbol")
        node = group(str(row.get("folder", "")))
        defs = node.find("ComponentDefinitions")
        d = _sub(defs, "TComponentDefinition", StateIndex="0")
        existing = None
        if row.get("cmp"):
            try:
                existing = index.component(str(row["cmp"]))
            except CmpLibError as exc:
                problems.append(f"{label}: {exc}")
        if existing:
            _sub(d, "HRID", existing[0])
        _sub(d, "GUID", str(uuid.uuid4()))
        _sub(d, "ParentGroup", href=f"#{node.get('id')}")
        pel = _sub(d, "Parameters")
        for name, rid in ref.parameters.items():
            p = _sub(pel, "TParameter")
            _sub(p, "RequiredParameter", href=f"#{rid}")
            value = params.get(name, "")
            if value != "":
                _sub(p, "ValueTemplate", value)
                _sub(p, "Value", value)
            _sub(p, "RealValue", "NaN")
        mel = _sub(d, "ModelChoices")
        if row.get("symbol") and ref.symbol_slots:
            lid = link(str(row["symbol"]), "SCHLIB")
            if lid:
                mc = _sub(mel, "TModelChoice")
                _sub(mc, "RequiredModel", href=f"#{ref.symbol_slots[0]}")
                _sub(mc, "ModelLink", href=f"#{lid}")
        for slot, name in zip(ref.footprint_slots, footprints):
            lid = link(name, "PCBLIB")
            if lid:
                mc = _sub(mel, "TModelChoice")
                _sub(mc, "RequiredModel", href=f"#{slot}")
                _sub(mc, "ModelLink", href=f"#{lid}")
        tel = _sub(d, "ComponentTypes")
        type_guid = str(row.get("type_guid") or ref.type_guid)
        if type_guid:
            _sub(tel, "Value", type_guid)
        if existing:
            base, rev, item = existing
            _sub(d, "ItemHRID", base)
            _sub(d, "RevisionGUID", str(item.get("revision", "")).lower())
            _sub(d, "RevisionId", str(rev))
        for tag in _TRAILER:
            text = {"ReservationResult": "rsUndefined", "PartChoiceListChanged": "false",
                    "OriginalPartChoiceListLoaded": "false",
                    "CanChangePartChoices": "true"}.get(tag)
            _sub(d, tag, text)
        summary_rows.append({"row": number, "label": str(label),
                             "action": f"new revision of {existing[0]}" if existing
                             else "new component",
                             "folder": "/".join(_folder_parts(str(row.get("folder", "")))),
                             "symbol": row.get("symbol", ""), "footprints": footprints})
    if problems:
        raise CmpLibError("; ".join(problems))
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode").replace(" />", "/>")
    text = '<?xml version="1.0"?>\n' + body + "\n"
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    summary = {"components": len(rows), "new": sum(1 for r in rows if not r.get("cmp")),
               "revised": sum(1 for r in rows if r.get("cmp")),
               "model_links": len(link_ids), "rows": summary_rows,
               "template_revision_guid": _text(root, "TemplateRevisionGUID")}
    return text, summary


def write_component_set(reference: str | Path, rows: list[dict], db: str | Path,
                        out_path: str | Path) -> dict:
    text, summary = build_component_set(reference, rows, db)
    out = Path(out_path)
    if out.suffix.lower() != ".cmplib":
        out = out.with_suffix(".CmpLib")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))
    summary["written"] = str(out)
    return summary


# ----------------------------------------------------------------------- read

def read_component_set(path: str | Path) -> dict:
    """Rows of a ``.CmpLib``: per component its number (if saved), folder,
    symbol and footprint numbers, and parameter values, in the form
    build_component_set takes back."""
    ref = read_reference(path)
    root = ref.root
    names = {rid: name for name, rid in ref.parameters.items()}
    links = {el.get("id"): (_text(el, "HRID") or _text(el, "ItemGUID"), _text(el, "ModelKind"))
             for el in root.iterfind("ModelLinks/TModelLink")}
    rows = []
    for d in root.iter("TComponentDefinition"):
        parent = d.find("ParentGroup")
        folder = ""
        if parent is not None:
            gid = (parent.get("href") or "").lstrip("#")
            g = next((e for e in root.iter("TGroup") if e.get("id") == gid), None)
            folder = _text(g, "Path").replace("\\", "/")
        row: dict[str, Any] = {"cmp": _text(d, "ItemHRID") or _text(d, "HRID"),
                               "folder": folder, "symbol": "", "footprints": []}
        for p in d.iterfind("Parameters/TParameter"):
            rid = (p.find("RequiredParameter").get("href") or "").lstrip("#")
            value = _text(p, "Value")
            if rid in names and value:
                row[names[rid]] = value
        for mc in d.iterfind("ModelChoices/TModelChoice"):
            lid = (mc.find("ModelLink").get("href") or "").lstrip("#")
            name, kind = links.get(lid, ("", ""))
            if kind == "SCHLIB":
                row["symbol"] = name
            elif kind == "PCBLIB":
                row["footprints"].append(name)
        rows.append(row)
    return {"rows": rows, "parameters": list(ref.parameters),
            "required": sorted(ref.required), "footprint_columns": len(ref.footprint_slots)}


def rows_to_csv(rows: list[dict], parameters: Iterable[str], out_path: str | Path) -> str:
    """One CSV row per component, footprints ``;``-joined (Excel opens it)."""
    params = list(parameters)
    head = ["cmp", "folder", "symbol", "footprints"] + params
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        for r in rows:
            w.writerow([r.get("cmp", ""), r.get("folder", ""), r.get("symbol", ""),
                        ";".join(r.get("footprints", []))] + [r.get(p, "") for p in params])
    return str(out)


def rows_from_csv(path: str | Path) -> list[dict]:
    """Rows from a CSV in the rows_to_csv layout; empty cells are left out."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = []
        for raw in csv.DictReader(fh):
            row = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
            rows.append({k: v for k, v in row.items() if v != ""})
    return [r for r in rows if r]
