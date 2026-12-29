# SPDX-License-Identifier: Apache-2.0
"""Component set files (.CmpLib): building a batch from rows against a
made-up reference and library scan, and reading it back."""
from __future__ import annotations

import asyncio
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from eda_agent import cmplib

VAULT = "11111111-2222-3333-4444-555555555555"
TYPE = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

_REFERENCE = f"""<?xml version="1.0"?>
<TComponentSet id="0">
  <VaultGUID>{VAULT}</VaultGUID>
  <VaultName>Test</VaultName>
  <RequiredParameters>
    <TRequiredParameter id="1"><HRID>Comment</HRID><IsRequired>true</IsRequired><IsReadOnly>false</IsReadOnly></TRequiredParameter>
    <TRequiredParameter id="2"><HRID>Description</HRID><IsRequired>true</IsRequired><IsReadOnly>false</IsReadOnly></TRequiredParameter>
    <TRequiredParameter id="3"><HRID>Package / Case</HRID><IsRequired>false</IsRequired><IsReadOnly>false</IsReadOnly></TRequiredParameter>
  </RequiredParameters>
  <RequiredModels>
    <TRequiredModel id="4"><ModelKind>PCBLIB</ModelKind></TRequiredModel>
    <TRequiredModel id="5"><ModelKind>PCBLIB</ModelKind></TRequiredModel>
    <TRequiredModel id="6"><ModelKind>SCHLIB</ModelKind></TRequiredModel>
  </RequiredModels>
  <RequiredComponentTypes><DefaultValue>{TYPE}</DefaultValue></RequiredComponentTypes>
  <ModelLinks><TModelLink id="7"><HRID>SYM-000009-1</HRID><ModelKind>SCHLIB</ModelKind></TModelLink></ModelLinks>
  <TopGroup id="8" StateIndex="2">
    <Parameters/><ModelChoices/><ComponentTypes/><ComponentSet href="#0"/>
    <ItemNamingScheme>CMP-{{00000000}}</ItemNamingScheme>
    <Groups><TGroup id="9"><HRID>Old</HRID></TGroup></Groups>
    <ComponentDefinitions/>
  </TopGroup>
  <TemplateVaultGUID>{VAULT}</TemplateVaultGUID>
  <TemplateRevisionGUID>TEMPLATE-REV</TemplateRevisionGUID>
</TComponentSet>
"""


def _model(name, item, rev, folder="Models/Symbols"):
    return {"name": name, "itemInternalId": item, "revisionInternalId": rev,
            "folder": {"path": folder}}


@pytest.fixture()
def setup(tmp_path: Path):
    db = tmp_path / "db"
    db.mkdir()
    (db / "a365_symbols.json").write_text(json.dumps([
        _model("SYM-000052-1", "s52", "s52r1"), _model("SYM-000052-2", "s52", "s52r2")]))
    (db / "a365_footprints.json").write_text(json.dumps([
        _model("PCC-000900-1", "p900", "p900r1", "Models/Footprints"),
        _model("PCC-000901-3", "p901", "p901r3", "Models/Footprints")]))
    (db / "a365_folders.json").write_text(json.dumps([
        {"folderId": "f-ldo", "path": "Components/Power/LDO"},
        {"folderId": "f-sym", "path": "Models/Symbols"}]))
    (db / "a365_components.json").write_text(json.dumps([
        {"name": "CMP-00000119-1", "revision": "C119R1"},
        {"name": "CMP-00000119-2", "revision": "C119R2"}]))
    ref = tmp_path / "ref.CmpLib"
    ref.write_text(_REFERENCE)
    return ref, db, tmp_path


def _row(**extra):
    row = {"folder": "Components/Power/LDO", "symbol": "SYM-52",
           "footprints": "PCC-900;PCC-000901", "Comment": "LDO1",
           "Description": "IC, LDO, TEST"}
    row.update(extra)
    return row


def test_builds_new_and_revised_components(setup):
    ref, db, tmp = setup
    out = tmp / "batch.CmpLib"
    summary = cmplib.write_component_set(
        ref, [_row(), _row(cmp="CMP-119", Comment="LDO2")], db, out)
    assert summary["new"] == 1 and summary["revised"] == 1
    assert summary["model_links"] == 3          # shared links written once
    raw = out.read_bytes()
    assert raw.startswith(b'<?xml version="1.0"?>\r\n') and b" />" not in raw
    root = ET.fromstring(raw)
    links = {e.findtext("HRID"): e for e in root.iter("TModelLink")}
    assert set(links) == {"SYM-000052-2", "PCC-000900-1", "PCC-000901-3"}
    assert links["SYM-000052-2"].findtext("RevisionGUID") == "S52R2"
    assert links["SYM-000052-2"].findtext("FolderGUID") == "F-SYM"
    defs = list(root.iter("TComponentDefinition"))
    assert len(defs) == 2
    first, second = defs
    choices = [(c.find("RequiredModel").get("href"), c.find("ModelLink").get("href"))
               for c in first.iter("TModelChoice")]
    assert [r for r, _ in choices] == ["#6", "#4", "#5"]
    assert first.findtext("ComponentTypes/Value") == TYPE
    assert second.findtext("ItemHRID") == "CMP-00000119"
    assert second.findtext("RevisionGUID") == "c119r2"
    assert second.findtext("RevisionId") == "2"
    leaf = next(g for g in root.iter("TGroup") if g.findtext("HRID") == "LDO")
    assert leaf.findtext("GUID") == "F-LDO"
    assert leaf.findtext("Path") == "Components\\Power\\LDO"
    assert not any(g.findtext("HRID") == "Old" for g in root.iter("TGroup"))
    assert root.findtext("TemplateRevisionGUID") == "TEMPLATE-REV"
    ids = [e.get("id") for e in root.iter() if e.get("id")]
    assert len(ids) == len(set(ids))


def test_every_problem_is_listed_and_nothing_written(setup):
    ref, db, tmp = setup
    bad = [_row(Description="", Colour="red", footprints="PCC-900;PCC-901;PCC-902"),
           _row(symbol="SYM-777", folder="Components/Nowhere")]
    with pytest.raises(cmplib.CmpLibError) as err:
        cmplib.write_component_set(ref, bad, db, tmp / "x.CmpLib")
    text = str(err.value)
    for part in ("Colour", "required parameters empty: Description", "3 footprints",
                 "SYM-777", "Components/Nowhere"):
        assert part in text
    assert not (tmp / "x.CmpLib").exists()


def test_named_revision_and_missing_revision(setup):
    ref, db, _ = setup
    index = cmplib.LibraryIndex.load(db)
    assert index.model("SYM-000052-1")[1] == 1
    with pytest.raises(cmplib.CmpLibError):
        index.model("SYM-000052-5")


def test_round_trip_through_csv(setup):
    ref, db, tmp = setup
    out = tmp / "batch.CmpLib"
    cmplib.write_component_set(ref, [_row(**{"Package / Case": "SOT-23-5"})], db, out)
    read = cmplib.read_component_set(out)
    assert read["footprint_columns"] == 2
    row = read["rows"][0]
    assert row["symbol"] == "SYM-000052-2"
    assert row["footprints"] == ["PCC-000900-1", "PCC-000901-3"]
    assert row["folder"] == "Components/Power/LDO"
    assert row["Package / Case"] == "SOT-23-5"
    csv_path = cmplib.rows_to_csv(read["rows"], read["parameters"], tmp / "t.csv")
    again = cmplib.rows_from_csv(csv_path)
    assert again[0]["footprints"] == "PCC-000900-1;PCC-000901-3"
    cmplib.write_component_set(out, again, db, tmp / "again.CmpLib")
    assert cmplib.read_component_set(tmp / "again.CmpLib")["rows"][0]["Comment"] == "LDO1"


def test_tools_answer(setup):
    from eda_agent.tools.cmplib import register_cmplib_tools
    ref, db, tmp = setup
    tools = {}

    class _Mcp:
        def tool(self):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco
    register_cmplib_tools(_Mcp())
    built = asyncio.run(tools["lib_cmplib_build"](
        str(ref), str(tmp / "t.CmpLib"), rows=[_row()], database_dir=str(db)))
    assert built["ok"] and built["new"] == 1
    read = asyncio.run(tools["lib_cmplib_read"](str(tmp / "t.CmpLib"),
                                                csv_out=str(tmp / "t.csv")))
    assert read["ok"] and Path(read["csv"]).is_file()
    failed = asyncio.run(tools["lib_cmplib_build"](str(ref), str(tmp / "u.CmpLib"),
                                                   database_dir=str(db)))
    assert failed == {"ok": False, "reason": "give rows or rows_file"}
