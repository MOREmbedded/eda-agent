# SPDX-License-Identifier: Apache-2.0
"""The where-used index: every project and release read once, answers offline,
and "not used" never said about something that was not read."""
from __future__ import annotations

import json

import pytest

from eda_agent import altium365_where_used as wu
from eda_agent.altium365 import Altium365Error

WS = "https://example.365.altium.com/"


def _bom(*ids: str, outside: int = 0) -> list[dict]:
    items = [{"component": {"id": i, "comment": i, "isManaged": True}} for i in ids]
    items += [{"component": {"id": f"loose{n}", "comment": "R", "isManaged": False}}
              for n in range(outside)]
    return [{"name": "[No Variations]", "bom": {"bomItems": items}}]


class Service:
    """Projects with a design and releases, component revisions by id, and
    the ways the live service was seen to fail: a BOM that times out, an id
    it does not know."""

    def __init__(self):
        self.projects = {
            "p1": {"name": "Amp", "updatedAt": "1", "design": _bom("c1", "c2"),
                   "releases": [("2026-01-02", _bom("c1old"))]},
            "p2": {"name": "Modem", "updatedAt": "1", "design": _bom("c3"), "releases": []},
        }
        self.parts = {
            "c1": ("CMP-1-2", "AMP7", ["SYM-1-3"], ["PCC-1-1"]),
            "c1old": ("CMP-1-1", "AMP7", ["SYM-1-2"], ["PCC-1-1"]),
            "c2": ("CMP-2-1", "10k", ["SYM-2-1"], ["PCC-2-1"]),
            "c3": ("CMP-3-1", "LNA9", ["SYM-3-1"], ["PCC-2-1"])}
        self.slow: dict[str, int] = {}     # project id -> timeouts still to come
        self.refuse = ""                   # an error every request gets
        self.asked: list[tuple[str, str]] = []
        self.release_page = 2

    def permitted(self, url):
        return url

    def describe_type(self, name):
        return {"fields": [{"name": n} for n in ("id", "name", "updatedAt")]}

    def read(self, query, variables=None, remember=True):
        assert "mutation" not in query and not remember
        if self.refuse:
            raise Altium365Error(self.refuse)
        if "desProjects(" in query:
            keys = list(self.projects)
            at = int(variables["after"] or 0)
            self.asked.append(("list", str(at)))
            return {"desProjects": {
                "pageInfo": {"hasNextPage": at + 1 < len(keys), "endCursor": str(at + 1)},
                "nodes": [{"id": k, "name": self.projects[k]["name"],
                           "updatedAt": self.projects[k]["updatedAt"]} for k in keys[at:at + 1]]}}
        if "nodes(ids" in query:
            self.asked.append(("parts", ",".join(variables["ids"])))
            if "bad" in variables["ids"]:
                raise Altium365Error("GraphQL errors: The ID `bad` has an invalid format")
            return {"nodes": [self._part(i) for i in variables["ids"]]}
        pid = variables["id"]
        what = "releases" if "releases(" in query else "design"
        self.asked.append((what, pid))
        if self.slow.get(pid):
            self.slow[pid] -= 1
            raise Altium365Error("GraphQL errors: The request timed out")
        project = self.projects[pid]
        if what == "design":
            return {"desProjectById": {"id": pid, "name": project["name"],
                                       "design": {"variants": project["design"]}}}
        at, rows = int(variables["after"] or 0), project["releases"]
        page = rows[at:at + self.release_page]
        end = at + len(page)
        return {"desProjectById": {"design": {"releases": {
            "pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)},
            "nodes": [{"releaseId": f"r{at + n}", "createdAt": f"{day}T00:00:00Z",
                       "variants": bom} for n, (day, bom) in enumerate(page)]}}}}

    def _part(self, i):
        if i not in self.parts:
            return None
        name, comment, symbols, footprints = self.parts[i]
        return {"id": i, "name": name, "comment": comment, "details": {
            "symbols": [{"name": s} for s in symbols],
            "footprints": [{"name": f} for f in footprints]}}


@pytest.fixture
def service():
    return Service()


def scan(service, db, **more):
    return wu.scan_where_used(service, WS, db, pause=lambda _s: None, **more)


def ask(db, *items):
    return {a["item"]: a for a in wu.where_used(db, items)["items"]}


def test_a_symbol_is_found_in_the_design_and_in_a_release_of_an_older_revision(service, tmp_path):
    done = scan(service, tmp_path)
    assert done["complete"] and done["projects_read"] == 2 and done["unused_is_certain"]
    got = ask(tmp_path, "SYM-1")["SYM-1"]
    assert got["used"] and got["matched_as"] == ["symbol"]
    (amp,) = got["projects"]
    assert amp["project"] == "Amp" and amp["in_current_design"]
    assert amp["components"][0]["symbols"] == ["SYM-1-3"]
    assert amp["releases"] == [{"created": "2026-01-02", "components": [
        {"component": "CMP-1-1", "comment": "AMP7", "symbols": ["SYM-1-2"],
         "footprints": ["PCC-1-1"]}]}]


def test_a_revision_is_only_that_revision(service, tmp_path):
    scan(service, tmp_path)
    old = ask(tmp_path, "sym-1-2")["sym-1-2"]["projects"]
    assert [p["in_current_design"] for p in old] == [False] and old[0]["releases"]


def test_a_footprint_shared_by_two_projects_a_comment_and_an_mpn(service, tmp_path):
    (tmp_path / "components.json").write_text(json.dumps([
        {"id": "c3", "name": "CMP-3-1", "item": "CMP-3", "comment": "LNA9",
         "symbols": ["SYM-3-1"], "footprints": ["PCC-2-1"],
         "manufacturer_parts": [{"mpn": "LNA9-TR"}]}]), "utf-8")
    scan(service, tmp_path)
    # The library held c3, so the service was not asked about it.
    assert not any("c3" in ids for what, ids in service.asked if what == "parts")
    got = ask(tmp_path, "PCC-2", "amp7", "LNA9-TR")
    assert [p["project"] for p in got["PCC-2"]["projects"]] == ["Amp", "Modem"]
    assert got["amp7"]["matched_as"] == ["component"]
    assert [p["project"] for p in got["LNA9-TR"]["projects"]] == ["Modem"]


def test_unused_is_said_plainly_only_when_everything_was_read(service, tmp_path):
    scan(service, tmp_path)
    assert ask(tmp_path, "SYM-9")["SYM-9"]["verdict"] == "not used in any project or release"
    service.projects["p2"]["updatedAt"] = "2"
    service.slow["p2"] = 99
    done = scan(service, tmp_path)
    assert not done["unused_is_certain"]
    assert done["projects_not_read"][0]["project"] == "Modem"
    verdict = ask(tmp_path, "SYM-9")["SYM-9"]["verdict"]
    assert "1 projects were not read" in verdict and "do not call it unused" in verdict


def test_a_project_without_a_bom_is_named_in_the_verdict(service, tmp_path):
    service.projects["p2"]["design"] = []
    done = scan(service, tmp_path)
    assert done["projects_without_a_bom"] == ["Modem"] and not done["unused_is_certain"]
    assert "could not be checked: Modem" in ask(tmp_path, "SYM-9")["SYM-9"]["verdict"]


def test_a_component_the_service_cannot_name_keeps_unused_uncertain(service, tmp_path):
    service.projects["p2"]["design"] = _bom("c3", "bad", "gone")
    done = scan(service, tmp_path)
    assert done["component_revisions_unknown"] == 2 and not done["unused_is_certain"]
    # The bad id did not cost the good ones in its request.
    assert ask(tmp_path, "SYM-3")["SYM-3"]["used"]
    assert "2 placed component revisions" in ask(tmp_path, "SYM-9")["SYM-9"]["verdict"]


def test_parts_from_outside_the_workspace_are_named_but_are_no_gap(service, tmp_path):
    service.projects["p1"]["design"] = _bom("c1", outside=2)
    done = scan(service, tmp_path)
    assert done["projects_with_parts_from_outside"] == ["Amp"] and done["unused_is_certain"]


def test_a_slow_bom_is_asked_again(service, tmp_path):
    service.slow["p1"] = 2
    assert scan(service, tmp_path)["unused_is_certain"]


def test_a_refused_login_stops_the_scan_instead_of_failing_every_project(service, tmp_path):
    scan(service, tmp_path)
    service.refuse = "Altium 365 did not accept the token (HTTP 401)"
    with pytest.raises(Altium365Error, match="token"):
        scan(service, tmp_path, max_age_hours=0)
    assert ask(tmp_path, "SYM-1")["SYM-1"]["used"]        # what was read is kept


def test_only_what_changed_or_is_old_is_read_again(service, tmp_path):
    scan(service, tmp_path)
    service.asked.clear()
    again = scan(service, tmp_path)
    assert again["projects_read_now"] == 0 and again["projects_kept"] == 2
    assert {what for what, _ in service.asked} == {"list"}
    service.projects["p2"].update(updatedAt="2", design=_bom("c1"))
    assert scan(service, tmp_path)["projects_read_now"] == 1
    assert [p["project"] for p in ask(tmp_path, "SYM-1")["SYM-1"]["projects"]] == ["Amp", "Modem"]
    assert not ask(tmp_path, "SYM-3")["SYM-3"]["used"]
    assert scan(service, tmp_path, max_age_hours=0)["projects_read_now"] == 2


def test_a_deleted_project_leaves_the_answers(service, tmp_path):
    scan(service, tmp_path)
    del service.projects["p2"]
    scan(service, tmp_path)
    assert not ask(tmp_path, "SYM-3")["SYM-3"]["used"]


def test_a_scan_out_of_time_says_so_and_goes_on_from_there(service, tmp_path, monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(wu, "_now", lambda: next(clock))
    first = scan(service, tmp_path, workers=1, max_seconds=5)
    assert not first["complete"] and "call again" in first["note"]
    assert not first["unused_is_certain"]
    assert first["projects_read_now"] < 2
    done = scan(service, tmp_path, workers=1, max_seconds=500)
    assert done["complete"] and done["unused_is_certain"]
    assert done["projects_read_now"] + first["projects_read_now"] == 2


def test_every_page_of_releases_is_read(service, tmp_path):
    service.projects["p2"]["releases"] = [(f"2026-02-0{n}", _bom("c2")) for n in range(1, 6)]
    scan(service, tmp_path)
    modem = [p for p in ask(tmp_path, "SYM-2")["SYM-2"]["projects"] if p["project"] == "Modem"]
    assert len(modem[0]["releases"]) == 5 and not modem[0]["in_current_design"]


def test_an_unknown_name_says_the_library_has_none_either(service, tmp_path):
    (tmp_path / "components.json").write_text(json.dumps([
        {"id": "x", "name": "CMP-8-1", "symbols": ["SYM-8-1"], "footprints": []}]), "utf-8")
    scan(service, tmp_path)
    got = ask(tmp_path, "SYM-8", "SYM-77")
    assert "note" not in got["SYM-8"] and "no item of this name" in got["SYM-77"]["note"]


def test_no_index_says_what_to_run(tmp_path):
    with pytest.raises(Altium365Error, match="altium365_scan_where_used"):
        wu.where_used(tmp_path, ["SYM-1"])


def test_the_index_of_another_workspace_is_not_mixed_in(service, tmp_path):
    scan(service, tmp_path)
    with pytest.raises(Altium365Error, match="is the index of"):
        wu.scan_where_used(service, "https://other.365.altium.com/", tmp_path)
