# SPDX-License-Identifier: Apache-2.0
"""Patterns a library already follows, learned from its offline copy, and a
plan for a new part built from them.

A managed library answers most of the questions a new part raises: which
folder and type a part of this family goes in, which symbol and footprint
its siblings use, how their Comment and Description are written and which
parameters they carry. :func:`learn_patterns` reads that from the database
that ``altium365_scan_library`` (or a workspace's own scan scripts) wrote,
and :func:`plan_part` turns it into a proposal for one MPN: whether it
already exists, its closest siblings, what to reuse and what to make.

Everything here is offline and read-only: no Altium, no network. The
results are proposals with the evidence behind them, never changes.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

#: Packaging and reel suffixes that name the same part on another carrier.
_PACKAGING = re.compile(
    r"(?:[-/#](?:TR|T&R|TRPBF|PBF|REEL7?|R7|R13|CT|CUT|TAPE|T|R))+$", re.I)

#: Parameters that name a part's package, most specific first.
PACKAGE_PARAMETERS = ("Case Code (Imperial)", "Manufacturer Size Code",
                      "Case/Package", "Package / Case", "Package", "Outline")

#: Package words found in descriptions and footprint names.
_PACKAGE_WORD = re.compile(
    r"\b(0[1-9]0[1-9]|1[0-9]0[0-9]|12[0-9]{2}|2[0-9]{3}|"
    r"(?:SOT|SOD|SC|DFN|QFN|VQFN|UQFN|WQFN|LGA|BGA|TFBGA|UFBGA|LFBGA|FBGA|WLCSP|"
    r"LQFP|TQFP|QFP|SOIC|SOP|SSOP|TSSOP|MSOP|TSOP|DPAK|D2PAK|PowerPAK|TO)"
    r"[- ]?\d{1,3}[A-Z]?)\b", re.I)

#: A Comment written as a house name: four or more upper-case words joined by
#: hyphens, e.g. ``CAP-RF-0603-250V-0.1pF-3pF``.
_HOUSE_NAME = re.compile(r"[A-Z0-9][A-Z0-9.%µ]*(?:-[A-Z0-9.%µ]+){3,}", re.I)

#: A parameter's share of a type's parts above which it is listed as part of
#: that type's minimum set.
MINIMUM_SHARE = 0.8


# --- loading ------------------------------------------------------------------

def _first_file(db: Path, names: Iterable[str]) -> Optional[Path]:
    for name in names:
        path = db / name
        if path.is_file():
            return path
    return None


def _json(path: Optional[Path]) -> Any:
    if path is None:
        return None
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None


def _text(value: Any) -> str:
    """A folder or lifecycle that may come as a plain string or as the API's
    ``{"path": ...}`` / ``{"name": ...}`` object."""
    if isinstance(value, dict):
        return str(value.get("path") or value.get("name") or "")
    return str(value or "")


def base_item(name: str) -> str:
    """An item name without its revision: ``SYM-000004-4`` -> ``SYM-000004``."""
    match = re.fullmatch(r"(.+)-(\d+)", name or "")
    return match.group(1) if match else (name or "")


@dataclass
class Library:
    """A scanned library: components plus the symbol, footprint and 3D items
    they point at, keyed by item name without revision."""
    components: list[dict]
    symbols: dict[str, dict] = field(default_factory=dict)
    footprints: dict[str, dict] = field(default_factory=dict)
    models3d: list[dict] = field(default_factory=list)
    source: str = ""

    @property
    def engineered(self) -> list[dict]:
        return [c for c in self.components if not is_generic(c)]


def _items(raw: Any) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        key = base_item(item["name"])
        record = {"name": item["name"], "item": key,
                  "comment": item.get("comment") or "",
                  "description": item.get("description") or "",
                  "folder": _text(item.get("folder")),
                  "lifecycle": _text(item.get("lifecycle") or item.get("lifeCycleState")),
                  "used_by_components": item.get("used_by_components", 0)}
        # Keep the newest revision's text: higher revision numbers win.
        if key not in out or _revision(item["name"]) >= _revision(out[key]["name"]):
            out[key] = record
    return out


def _revision(name: str) -> int:
    match = re.search(r"-(\d+)$", name or "")
    return int(match.group(1)) if match else 0


def load_library(db: str | Path) -> Library:
    """Read a library database folder. Takes both the file names
    ``altium365_scan_library`` writes (``components.json``...) and the
    ``a365_`` prefixed ones of a workspace's own scan scripts."""
    folder = Path(db)
    comp = _json(_first_file(folder, ("a365_components.json", "components.json")))
    if not isinstance(comp, list):
        raise FileNotFoundError(f"no components.json in {folder}")
    symbols = _json(_first_file(folder, ("a365_symbols.json", "symbols.json")))
    footprints = _json(_first_file(folder, ("a365_footprints.json", "footprints.json")))
    models = _json(_first_file(folder, ("a365_models3d.json", "models3d.json")))
    if isinstance(models, dict):
        models = models.get("items") or []
    return Library(components=[c for c in comp if isinstance(c, dict)],
                   symbols=_items(symbols), footprints=_items(footprints),
                   models3d=[m for m in models or [] if isinstance(m, dict)],
                   source=str(folder))


# --- reading one component ----------------------------------------------------

def is_generic(c: dict) -> bool:
    generic = c.get("generic")
    if isinstance(generic, bool):
        return generic
    if isinstance(generic, str):
        return generic.strip().lower() in ("yes", "true", "1")
    return (c.get("folder") or "").startswith("Components (Generics")


def mpn_of(c: dict) -> tuple[str, str]:
    """(MPN, manufacturer) of a component: its first manufacturer part, else
    its Manufacturer Part Number / Manufacturer parameters."""
    for part in c.get("manufacturer_parts") or []:
        if part.get("mpn"):
            return str(part["mpn"]).strip(), str(part.get("manufacturer") or "").strip()
    params = c.get("parameters") or {}
    return (str(params.get("Manufacturer Part Number") or "").strip(),
            str(params.get("Manufacturer") or "").strip())


def bare_mpn(mpn: str) -> str:
    """An MPN folded for comparison: upper case, packaging suffix dropped."""
    text = (mpn or "").strip().upper()
    stripped = _PACKAGING.sub("", text)
    return stripped if len(stripped) >= 4 else text


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or "")).upper()
    return re.sub(r"[\s_]+", "", text.replace("Ω", "OHM").replace("µ", "U"))


def type_of(c: dict) -> str:
    return (c.get("type") or "").strip() or (c.get("folder") or "").split("/", 1)[-1]


def type_group(type_path: str) -> str:
    """The top level of a component type path: ``Diode/TVS`` -> ``Diode``."""
    return (type_path or "").split("/")[0]


def package_of(c: dict) -> str:
    params = c.get("parameters") or {}
    for key in PACKAGE_PARAMETERS:
        value = str(params.get(key) or "").strip()
        if value:
            return value
    found = package_words(c.get("description") or "")
    return found[0] if found else ""


def package_words(text: str) -> list[str]:
    """Package words in a text, upper case without spaces or hyphens:
    ``"IND, RF, 16nH, 0603"`` -> ``["0603"]``."""
    return [re.sub(r"[- ]", "", m.group(1)).upper() for m in _PACKAGE_WORD.finditer(text or "")]


def package_key(text: str) -> str:
    """A package text folded for comparison: its first package word when it
    has one (``"0402 (1005 Metric)"`` -> ``0402``), else the whole text."""
    words = package_words(text or "")
    return words[0] if words else _norm(text or "")


def _lcp(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


# --- learning -------------------------------------------------------------------

def _description_roles(c: dict, common: Counter) -> tuple[str, ...]:
    """The description as a sequence of roles: a parameter name in braces
    where a field equals one of the part's parameter values, the literal
    word where it is common in the type, otherwise ``{?}``."""
    params = {name: _norm(v) for name, v in (c.get("parameters") or {}).items() if v}
    mpn = _norm(mpn_of(c)[0])
    roles = []
    for token in (t.strip() for t in (c.get("description") or "").split(",")):
        if not token:
            continue
        key = _norm(token)
        if mpn and key == mpn:
            roles.append("{MPN}")
            continue
        hit = next((name for name, v in params.items()
                    if v == key and name not in ("Manufacturer Part Number",)), None)
        if hit:
            roles.append("{" + hit + "}")
        elif common[token.upper()] >= 2:
            roles.append(token.upper())
        else:
            roles.append("{?}")
    return tuple(roles)


def _comment_style(c: dict) -> str:
    comment = (c.get("comment") or "").strip()
    mpn = mpn_of(c)[0]
    if mpn and bare_mpn(comment) == bare_mpn(mpn):
        return "mpn"
    if _HOUSE_NAME.fullmatch(comment):
        return "house_name"
    return "other"


def _families(parts: list[dict]) -> list[dict]:
    """MPN families: runs of MPNs (same manufacturer) that share a prefix of
    at least five characters and at least half their length."""
    by_mpn = sorted(((bare_mpn(mpn_of(c)[0]), mpn_of(c)[1].upper(), c)
                     for c in parts if mpn_of(c)[0]), key=lambda t: (t[1], t[0]))
    groups: list[list[tuple[str, str, dict]]] = []
    for entry in by_mpn:
        if groups:
            last = groups[-1]
            prefix = min(_lcp(entry[0], e[0]) for e in last)
            shortest = min(len(entry[0]), *(len(e[0]) for e in last))
            if entry[1] == last[0][1] and prefix >= 5 and prefix * 2 >= shortest:
                last.append(entry)
                continue
        groups.append([entry])
    families = []
    for group in groups:
        if len(group) < 2:
            continue
        stem = group[0][0][:min(_lcp(group[0][0], e[0]) for e in group[1:])]
        comps = [e[2] for e in group]
        families.append({
            "stem": stem, "manufacturer": mpn_of(comps[0])[1], "members": len(comps),
            "mpns": [mpn_of(c)[0] for c in comps][:12],
            "symbols": dict(Counter(base_item(s) for c in comps for s in c.get("symbols") or [] if s)),
            "footprints": dict(Counter(base_item(f) for c in comps
                                       for f in c.get("footprints") or [] if f)),
            "folders": dict(Counter(c.get("folder") or "" for c in comps)),
            "types": dict(Counter(type_of(c) for c in comps)),
        })
    families.sort(key=lambda f: (-f["members"], f["stem"]))
    return families


def learn_patterns(library: Library, *, top: int = 5) -> dict:
    """What the library's engineered parts have in common, per component
    type: folders, Comment style, Description grammar, the parameters most
    parts carry, the symbols and footprints shared between parts, package to
    footprint links, and MPN families."""
    parts = library.engineered
    by_type: dict[str, list[dict]] = defaultdict(list)
    for c in parts:
        by_type[type_of(c) or "(none)"].append(c)

    types = {}
    for name, members in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
        common = Counter(t.strip().upper() for c in members
                         for t in (c.get("description") or "").split(",") if t.strip())
        grammars = Counter(_description_roles(c, common) for c in members if c.get("description"))
        examples: dict[tuple, str] = {}
        for c in members:
            examples.setdefault(_description_roles(c, common), c.get("description") or "")
        filled = Counter(k for c in members for k, v in (c.get("parameters") or {}).items() if v)
        packages: dict[str, Counter] = defaultdict(Counter)
        for c in members:
            pkg = package_of(c)
            for fp in c.get("footprints") or []:
                if pkg and fp:
                    packages[package_key(pkg)][base_item(fp)] += 1
        types[name] = {
            "parts": len(members),
            "folders": dict(Counter(c.get("folder") or "" for c in members).most_common(top)),
            "comment_style": dict(Counter(_comment_style(c) for c in members)),
            "description_grammar": [
                {"pattern": ", ".join(g), "parts": n, "example": examples.get(g, "")}
                for g, n in grammars.most_common(top) if g],
            "minimum_parameters": sorted(k for k, n in filled.items()
                                         if n >= MINIMUM_SHARE * len(members)),
            "common_parameters": [k for k, _n in filled.most_common(15)],
            "symbols": dict(Counter(base_item(s) for c in members
                                    for s in c.get("symbols") or [] if s).most_common(top)),
            "footprints": dict(Counter(base_item(f) for c in members
                                       for f in c.get("footprints") or [] if f).most_common(top)),
            "package_footprints": {pkg: dict(fps.most_common(3))
                                   for pkg, fps in sorted(packages.items())},
        }

    symbol_use = Counter(base_item(s) for c in parts for s in c.get("symbols") or [] if s)
    footprint_use = Counter(base_item(f) for c in parts for f in c.get("footprints") or [] if f)
    shared_symbols = [{"symbol": s, "parts": n, **_item_text(library.symbols, s)}
                      for s, n in symbol_use.most_common() if n >= 2]
    shared_footprints = [{"footprint": f, "parts": n, **_item_text(library.footprints, f)}
                         for f, n in footprint_use.most_common() if n >= 2]
    families = _families(parts)
    with_mpn = sum(1 for c in parts if mpn_of(c)[0])
    in_family = sum(f["members"] for f in families)
    return {
        "source": library.source,
        "counts": {"components": len(library.components), "engineered": len(parts),
                   "with_mpn": with_mpn, "in_mpn_family": in_family,
                   "symbols": len(library.symbols), "footprints": len(library.footprints),
                   "models3d": len(library.models3d),
                   "unused_symbols": sum(1 for s in library.symbols if s not in symbol_use),
                   "unused_footprints": sum(1 for f in library.footprints
                                            if f not in footprint_use)},
        "comment_style": dict(Counter(_comment_style(c) for c in parts if mpn_of(c)[0])),
        "types": types,
        "families": families,
        "shared_symbols": shared_symbols,
        "shared_footprints": shared_footprints,
    }


def _item_text(items: dict[str, dict], key: str) -> dict:
    item = items.get(key) or {}
    return {"comment": item.get("comment", ""), "description": item.get("description", "")}


# --- planning one part -----------------------------------------------------------

def mpn_similarity(a: str, b: str) -> float:
    """How alike two folded MPNs are, 0..1: the shared prefix plus the shared
    suffix after a short differing middle (a value code such as 2R0/2R4 or
    16N/27N), over the longer length. Needs a prefix of four characters."""
    prefix = _lcp(a, b)
    if prefix < 4:
        return 0.0
    if a == b:
        return 1.0
    suffix = _lcp(a[prefix:][::-1], b[prefix:][::-1])
    middle = max(len(a), len(b)) - prefix - suffix
    if middle > 4:
        suffix = 0
    return round((prefix + suffix) / max(len(a), len(b)), 3)


def _score(new: str, new_maker: str, c: dict) -> float:
    mpn, maker = mpn_of(c)
    old = bare_mpn(mpn)
    if not old or not new:
        return 0.0
    score = mpn_similarity(new, old)
    if score and new_maker and maker and (new_maker.lower() in maker.lower()
                                          or maker.lower() in new_maker.lower()):
        score += 0.05
    return round(min(score, 1.0), 3)


def _brief(c: dict, score: Optional[float] = None) -> dict:
    mpn, maker = mpn_of(c)
    out = {"name": c.get("name", ""), "mpn": mpn, "manufacturer": maker,
           "comment": c.get("comment", ""), "description": c.get("description", ""),
           "folder": c.get("folder", ""), "type": type_of(c),
           "lifecycle": _text(c.get("lifecycle")),
           "symbols": [base_item(s) for s in c.get("symbols") or [] if s],
           "footprints": [base_item(f) for f in c.get("footprints") or [] if f],
           "package": package_of(c),
           "used_in_projects": c.get("used_in_projects") or []}
    if score is not None:
        out["score"] = score
    return out


def _fill_grammar(pattern: str, values: dict[str, str], mpn: str) -> tuple[str, list[str]]:
    missing = []

    def fill(match: re.Match) -> str:
        name = match.group(1)
        if name == "MPN":
            return mpn
        if values.get(name):
            return str(values[name])
        missing.append(name)
        return "{" + name + "}"
    return re.sub(r"\{([^}]*)\}", fill, pattern), missing


def _footprints_for_package(library: Library, words: list[str]) -> list[dict]:
    """Footprint items whose name or description carries every package word."""
    if not words:
        return []
    hits = []
    for key, item in library.footprints.items():
        text = _norm(item["comment"] + " " + item["description"])
        if all(_norm(w) in text for w in words):
            hits.append({"footprint": key, "comment": item["comment"],
                         "description": item["description"], "folder": item["folder"],
                         "used_by_components": item.get("used_by_components", 0)})
    hits.sort(key=lambda h: (-(h["used_by_components"] or 0), h["footprint"]))
    return hits


def _description_from(library: Library, sibling: dict, values: dict[str, str],
                      mpn: str, keep: Iterable[str] = ()) -> tuple[str, list[str]]:
    """The sibling's description with its fields re-filled for the new part:
    a field that is one of the sibling's parameter values becomes the new
    part's value for that parameter (or ``{Parameter}`` when not given), its
    MPN becomes the new MPN, a field common in the type stays as it is, and
    any other field becomes ``{?<sibling's text>}`` to be checked. Parameters
    named in ``keep`` (the package, when it is the same) keep the sibling's
    text."""
    keep = set(keep)
    kind = type_of(sibling)
    common = Counter(t.strip().upper() for c in library.engineered if type_of(c) == kind
                     for t in (c.get("description") or "").split(",") if t.strip())
    tokens = [t.strip() for t in (sibling.get("description") or "").split(",") if t.strip()]
    roles = _description_roles(sibling, common)
    out, missing = [], []
    for token, role in zip(tokens, roles):
        if role == "{MPN}":
            out.append(mpn)
        elif role == "{?}":
            out.append("{?" + token + "}")
            missing.append(token)
        elif role.startswith("{"):
            name = role[1:-1]
            if values.get(name):
                out.append(str(values[name]))
            elif name in keep:
                out.append(token)
            else:
                out.append(role)
                missing.append(name)
        else:
            out.append(token)
    return ", ".join(out), missing


def plan_part(library: Library, mpn: str, *, manufacturer: str = "",
              description: str = "", package: str = "", component_type: str = "",
              parameters: Optional[dict[str, str]] = None,
              patterns: Optional[dict] = None, siblings: int = 5) -> dict:
    """A proposal for a new part from the library's own patterns.

    Returns ``exists`` (components that already carry this MPN, packaging
    suffix ignored: reuse them), the closest ``siblings`` by MPN, and a
    ``proposal``: type, folder, symbol and footprint to reuse (or "new"),
    Comment, Description drafted in the type's grammar, and the parameters
    the type's parts carry. Each choice says why and how sure it is.
    """
    if not (mpn or "").strip():
        raise ValueError("mpn is empty")
    patterns = patterns or learn_patterns(library)
    wanted = bare_mpn(mpn)
    values = dict(parameters or {})
    if manufacturer.strip():
        values.setdefault("Manufacturer", manufacturer.strip())

    exists = [_brief(c) for c in library.components
              if bare_mpn(mpn_of(c)[0]) == wanted
              or (c.get("comment") and bare_mpn(c["comment"]) == wanted)]

    scored = sorted(((s, c) for c in library.engineered
                     if (s := _score(wanted, manufacturer, c)) > 0),
                    key=lambda sc: -sc[0])
    close = [_brief(c, s) for s, c in scored[:siblings]]
    strong = [b for b in close if b["score"] >= 0.5]

    # Type: the caller's, else the strong siblings' majority.
    kind = component_type.strip()
    kind_reason = "given"
    if not kind and strong:
        kind = Counter(b["type"] for b in strong).most_common(1)[0][0]
        kind_reason = f"{len(strong)} close siblings"
    type_patterns = patterns["types"].get(kind) or {}

    def majority(key: str) -> tuple[str, int]:
        votes = Counter(x for b in strong for x in (b[key] if isinstance(b[key], list)
                                                    else [b[key]]) if x)
        return votes.most_common(1)[0] if votes else ("", 0)

    folder, folder_votes = majority("folder")
    if not folder and type_patterns.get("folders"):
        folder = next(iter(type_patterns["folders"]))

    # Package: given, else from the description or the parameters.
    pkg = package.strip() or next(iter(package_words(description)), "") \
        or next((str(values[k]) for k in PACKAGE_PARAMETERS if values.get(k)), "")
    pkg_words = package_words(pkg) or ([_norm(pkg)] if pkg else [])

    symbol, symbol_votes = majority("symbols")
    share = symbol_votes / len(strong) if strong else 0.0
    if symbol and share >= 0.5:
        symbol_plan = {"action": "reuse", "symbol": symbol,
                       **_item_text(library.symbols, symbol),
                       "confidence": "high" if symbol_votes >= 2 and share >= 0.6 else "medium",
                       "why": f"used by {symbol_votes} of {len(strong)} close siblings"}
    elif symbol:
        symbol_plan = {"action": "check", "symbol": symbol,
                       **_item_text(library.symbols, symbol), "confidence": "low",
                       "why": (f"only {symbol_votes} of {len(strong)} close siblings use it: "
                               "the family varies (function, pin count); compare the pinout")}
    elif type_patterns.get("symbols"):
        first, n = next(iter(type_patterns["symbols"].items()))
        symbol_plan = {"action": "check", "symbol": first, **_item_text(library.symbols, first),
                       "confidence": "low",
                       "why": f"most used symbol of type {kind!r} ({n} parts); "
                              "check the pinout before reusing"}
    else:
        symbol_plan = {"action": "new", "confidence": "-",
                       "why": "no sibling or type symbol to reuse"}

    footprint_plan: dict[str, Any]
    by_package = (type_patterns.get("package_footprints") or {}).get(package_key(pkg)) \
        if pkg else None
    sets = Counter(tuple(b["footprints"]) for b in strong if b["footprints"])
    sibling_set, set_votes = sets.most_common(1)[0] if sets else ((), 0)
    sibling_pkgs = {package_key(b["package"]) for b in strong if b["footprints"] and
                    tuple(b["footprints"]) == sibling_set}
    if pkg:
        same_package = package_key(pkg) in sibling_pkgs
    else:
        same_package = (bool(sibling_set) and len(sibling_pkgs) == 1
                        and set_votes >= 0.6 * len(strong))

    def described(keys: Iterable[str]) -> list[dict]:
        return [{"footprint": k, **_item_text(library.footprints, k)} for k in keys]

    if sibling_set and same_package:
        footprint_plan = {"action": "reuse", "footprints": described(sibling_set),
                          "confidence": "high" if set_votes >= 2 else "medium",
                          "why": (f"{set_votes} of {len(strong)} close siblings in package "
                                  f"{pkg or next(iter(sibling_pkgs)) or '?'} use this set; "
                                  "confirm the land pattern against the drawing"),
                          **({"alternatives": [list(k) for k in sets if k != sibling_set]}
                             if len(sets) > 1 else {})}
    elif by_package:
        footprint_plan = {"action": "reuse", "footprints": described(list(by_package)[:3]),
                          "confidence": "medium",
                          "why": f"type {kind!r} parts in package {pkg} use them"}
    elif sibling_set:
        footprint_plan = {"action": "check", "footprints": described(sibling_set),
                          "confidence": "low",
                          "why": "siblings use it but their package differs or varies; "
                                 "check the drawing"}
    else:
        candidates = _footprints_for_package(library, pkg_words)[:5]
        footprint_plan = {"action": "check" if candidates else "new",
                          "candidates": candidates, "confidence": "low" if candidates else "-",
                          "why": ("footprints whose name or description names the package; "
                                  "compare with the drawing" if candidates else
                                  "nothing in the library names this package")}

    style = Counter(type_patterns.get("comment_style") or patterns.get("comment_style") or {})
    comment_style = style.most_common(1)[0][0] if style else "mpn"
    comment = mpn.strip() if comment_style != "house_name" else ""

    grammars = [g for g in type_patterns.get("description_grammar") or []
                if g["pattern"].replace("{?}", "").strip(", ")]
    values.setdefault("Manufacturer Part Number", mpn)
    best = next((c for s, c in scored[:siblings] if s >= 0.5 and c.get("description")), None)
    if description.strip():
        desc, missing = description.strip(), []
        desc_why = "given"
    elif best is not None:
        same = (not pkg and package_of(best)
                and len({package_key(b["package"]) for b in strong}) == 1) \
            or (pkg and package_key(pkg) == package_key(package_of(best)))
        desc, missing = _description_from(library, best, values, mpn,
                                          keep=PACKAGE_PARAMETERS if same else ())
        desc_why = (f"closest sibling {mpn_of(best)[0]}: {best.get('description')!r}; "
                    "fields in braces need this part's value")
    elif grammars:
        desc, missing = _fill_grammar(grammars[0]["pattern"], values, mpn)
        desc_why = (f"type grammar used by {grammars[0]['parts']} parts, "
                    f"e.g. {grammars[0]['example']!r}")
    else:
        desc, missing, desc_why = "", [], "no grammar learned for this type"

    params = list(type_patterns.get("minimum_parameters") or [])
    return {
        "mpn": mpn, "manufacturer": manufacturer,
        "exists": exists,
        "verdict": ("exists: reuse it" if exists else
                    "family: reuse what the siblings use" if strong else
                    "new: nothing close in the library"),
        "siblings": close,
        "proposal": {
            "type": {"value": kind, "why": kind_reason if kind else "unknown: give component_type"},
            "folder": {"value": folder,
                       "why": f"{folder_votes} close siblings" if folder_votes else
                              "type's most used folder" if folder else "unknown"},
            "symbol": symbol_plan,
            "footprint": footprint_plan,
            "comment": {"value": comment, "style": comment_style,
                        "why": "type's Comment style (share of parts): " + json.dumps(dict(style))},
            "description": {"value": desc, "missing": missing, "why": desc_why},
            "parameters": {"minimum": params, "given": values,
                           "missing": [p for p in params if not values.get(p)]},
            "package": pkg,
        },
        "source": library.source,
    }


# --- report ------------------------------------------------------------------------

def patterns_markdown(patterns: dict, *, types: int = 15, families: int = 25) -> str:
    """The learned patterns as a short Markdown report."""
    counts = patterns["counts"]
    lines = ["# Library patterns", "",
             f"Source: `{patterns['source']}`", "",
             f"- Engineered parts: {counts['engineered']} of {counts['components']} components; "
             f"{counts['with_mpn']} with an MPN, {counts['in_mpn_family']} in an MPN family.",
             f"- Symbols: {counts['symbols']} ({counts['unused_symbols']} unused); "
             f"footprints: {counts['footprints']} ({counts['unused_footprints']} unused).",
             f"- Comment style: {patterns['comment_style']}.", "",
             "## Types", ""]
    for name, t in list(patterns["types"].items())[:types]:
        lines += [f"### {name} ({t['parts']} parts)", ""]
        if t["folders"]:
            lines.append("- Folders: " + "; ".join(f"{k} ({v})" for k, v in t["folders"].items()))
        for g in t["description_grammar"][:3]:
            lines.append(f"- Description `{g['pattern']}` ({g['parts']}), e.g. `{g['example']}`")
        if t["minimum_parameters"]:
            lines.append("- Minimum parameters: " + ", ".join(t["minimum_parameters"]))
        if t["symbols"]:
            lines.append("- Symbols: " + ", ".join(f"{k} ({v})" for k, v in t["symbols"].items()))
        if t["footprints"]:
            lines.append("- Footprints: " + ", ".join(f"{k} ({v})"
                                                     for k, v in t["footprints"].items()))
        lines.append("")
    lines += ["## MPN families", "",
              "| Stem | Maker | Parts | Symbols | Footprints |", "| --- | --- | --- | --- | --- |"]
    for f in patterns["families"][:families]:
        lines.append(f"| {f['stem']} | {f['manufacturer']} | {f['members']} | "
                     f"{', '.join(f['symbols'])} | {', '.join(f['footprints'])} |")
    return "\n".join(lines) + "\n"


def write_patterns(patterns: dict, out_dir: str | Path) -> dict:
    """Write ``patterns.json`` and ``patterns.md`` into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "patterns.json").write_text(json.dumps(patterns, indent=1, ensure_ascii=False), "utf-8")
    (out / "patterns.md").write_text(patterns_markdown(patterns), "utf-8")
    return {"json": str(out / "patterns.json"), "markdown": str(out / "patterns.md")}


# --- a batch of parts ---------------------------------------------------------------

#: The order work is done in, fastest first.
WORK_ORDER = ("exists", "component only", "new footprint", "new symbol",
              "new symbol and footprint", "check")


def work_kind(plan: dict) -> str:
    """What a planned part needs: nothing (exists), only the component
    (symbol and footprint reused), a new footprint, a new symbol, both, or
    a human look first (a low-confidence reuse)."""
    if plan.get("exists"):
        return "exists"
    prop = plan["proposal"]
    sym, fp = prop["symbol"]["action"], prop["footprint"]["action"]
    if "check" in (sym, fp):
        return "check"
    if sym == "reuse" and fp == "reuse":
        return "component only"
    if sym == "reuse":
        return "new footprint"
    if fp == "reuse":
        return "new symbol"
    return "new symbol and footprint"


_PLAN_KEYS = ("manufacturer", "description", "package", "component_type", "parameters")


def plan_batch(library: Library, parts: list[dict], *,
               patterns: Optional[dict] = None) -> dict:
    """Plan many parts at once. Each part is a dict with ``mpn`` and any of
    manufacturer, description, package, component_type, parameters (the
    same keys as :func:`plan_part`); other keys (refdes, datasheet_url...)
    are passed through. Returns the plans in work order with counts."""
    patterns = patterns or learn_patterns(library)
    plans, seen = [], set()
    for part in parts:
        mpn = str(part.get("mpn") or "").strip()
        if not mpn or bare_mpn(mpn) in seen:
            continue
        seen.add(bare_mpn(mpn))
        kwargs = {k: part[k] for k in _PLAN_KEYS if part.get(k)}
        plan = plan_part(library, mpn, patterns=patterns, siblings=3, **kwargs)
        plan["work"] = work_kind(plan)
        plan["input"] = {k: v for k, v in part.items() if k not in ("mpn",) + _PLAN_KEYS}
        plans.append(plan)
    plans.sort(key=lambda p: (WORK_ORDER.index(p["work"]), p["mpn"]))
    counts: dict[str, int] = {}
    for p in plans:
        counts[p["work"]] = counts.get(p["work"], 0) + 1
    return {"parts": len(plans), "counts": counts, "plans": plans,
            "source": library.source}


def _cell(text: Any) -> str:
    return str(text or "").replace("|", "/").replace("\n", " ")


def batch_markdown(batch: dict) -> str:
    """A review page: one row per part in work order, what to reuse and
    what to make."""
    lines = ["# Library plan", "",
             f"{batch['parts']} parts: " + ", ".join(f"{n} {k}" for k, n in batch["counts"].items())
             + ".", "",
             "| Work | MPN | Type | Symbol | Footprints | Description | Missing values |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for p in batch["plans"]:
        if p["work"] == "exists":
            e = p["exists"][0]
            lines.append(f"| exists | {_cell(p['mpn'])} | {_cell(e['type'])} | "
                         f"{_cell(', '.join(e['symbols']))} | {_cell(', '.join(e['footprints']))} | "
                         f"{_cell(e['description'])} | use {e['name']} |")
            continue
        prop = p["proposal"]
        sym = prop["symbol"]
        fp = prop["footprint"]
        fps = [f["footprint"] for f in fp.get("footprints") or []] or \
            [c["footprint"] + "?" for c in fp.get("candidates") or []][:2]
        missing = prop["parameters"]["missing"] + [m for m in prop["description"]["missing"]
                                                   if m not in prop["parameters"]["missing"]]
        lines.append(
            f"| {p['work']} | {_cell(p['mpn'])} | {_cell(prop['type']['value'])} | "
            f"{_cell((sym.get('symbol') or 'new') + ' (' + sym['action'] + ')')} | "
            f"{_cell(', '.join(fps) or 'new')} ({_cell(fp['action'])}) | "
            f"{_cell(prop['description']['value'])} | {_cell(', '.join(missing))} |")
    return "\n".join(lines) + "\n"


def read_parts_file(path: str | Path) -> list[dict]:
    """Parts from a JSON list or a CSV whose header names an MPN column
    (mpn, mfr part number, manufacturer part number, part number) and
    optionally manufacturer, description, package, value, designator."""
    import csv
    p = Path(path)
    text = p.read_text("utf-8-sig")
    if p.suffix.lower() == ".json":
        data = json.loads(text)
        return [d for d in (data.get("parts", data) if isinstance(data, dict) else data)
                if isinstance(d, dict)]
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    rows = list(csv.DictReader(text.splitlines(), dialect=dialect))
    keys = {k.strip().lower(): k for k in (rows[0].keys() if rows else [])}

    def col(*names: str) -> Optional[str]:
        return next((keys[n] for n in names if n in keys), None)
    mpn = col("mpn", "mfr part number", "manufacturer part number", "part number", "mfr. #",
              "manufacturer pn")
    if mpn is None:
        raise ValueError("no MPN column (mpn, manufacturer part number, part number...)")
    maker = col("manufacturer", "mfr", "mfr.", "maker")
    desc = col("description", "desc")
    pkg = col("package", "case", "package / case", "footprint")
    value = col("value")
    refs = col("designator", "designators", "refdes", "reference")
    out = []
    for r in rows:
        part = {"mpn": (r.get(mpn) or "").strip()}
        for key, src in (("manufacturer", maker), ("description", desc), ("package", pkg),
                         ("value", value), ("refdes", refs)):
            if src and (r.get(src) or "").strip():
                part[key] = r[src].strip()
        if part["mpn"]:
            out.append(part)
    return out
