# SPDX-License-Identifier: Apache-2.0
"""Which openEMS engine a run uses.

openEMS 0.37.0 ignores an engine name it does not know, so a run asked for
the GPU engine there would silently be a plain one. The runner asks the
installed openEMS what it has, falls back to its default engine when the
one asked for cannot run, and the results always say which one it was."""

from __future__ import annotations

import json
import sys
import time

import pytest

from eda_agent import simulation as sim
from eda_agent.emc import openems as em

from .test_openems_model import FAKE, _model


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(FAKE))
    monkeypatch.delenv("EDA_AGENT_OPENEMS_ENGINE", raising=False)
    model = _model()
    model["points"] = 5
    return em.write_model(model, tmp_path)


def _solve(folder, **kw):
    started = em.start_run(folder, python=sys.executable, **kw)
    assert started["ok"], started
    deadline = time.time() + 60
    while em.run_status(folder)["state"] == "running" and time.time() < deadline:
        time.sleep(0.05)
    out = em.collect_results(folder, plot=False)
    assert out["ok"], out
    calls = json.loads((folder / "calls.json").read_text())["calls"]
    return out, [(c[1], c[2].get("engine", "")) for c in calls if c[0] == "run"]


def test_nothing_asked_leaves_the_choice_to_openems(folder):
    out, runs = _solve(folder)
    assert runs == [("exc1", ""), ("exc2", "")]
    assert out["engine"] == "default" and "engine_note" not in out


def test_the_gpu_engine_runs_where_openems_has_one(folder, monkeypatch):
    monkeypatch.setenv("FAKE_OPENEMS", "gpu")
    out, runs = _solve(folder, engine="gpu")
    assert runs == [("exc1", "gpu"), ("exc2", "gpu")]
    assert out["engine"] == "GPU" and "engine_note" not in out


@pytest.mark.parametrize("engine", ["gpu", "cpu"])
def test_an_older_openems_runs_its_default_and_the_result_says_so(folder, engine):
    out, runs = _solve(folder, engine=engine)
    assert runs == [("exc1", ""), ("exc2", "")]
    assert out["engine"] == "default"
    assert f"no {engine} engine" in out["engine_note"] and "0.37.0" in out["engine_note"]


def test_without_a_graphics_card_the_default_engine_solves(folder, monkeypatch):
    monkeypatch.setenv("FAKE_OPENEMS", "no-gpu")
    out, runs = _solve(folder, engine="gpu")
    assert runs == [("exc1", "gpu"), ("exc1", ""), ("exc2", "")]  # not tried again for port 2
    assert out["engine"] == "MULTITHREADED"
    assert "could not start its gpu engine" in out["engine_note"]


def test_the_setting_applies_to_every_run_and_the_call_wins_over_it(folder, monkeypatch):
    monkeypatch.setenv("FAKE_OPENEMS", "gpu")
    monkeypatch.setenv("EDA_AGENT_OPENEMS_ENGINE", "GPU")
    assert _solve(folder)[1][0] == ("exc1", "gpu")
    assert _solve(folder, engine="basic")[1][0] == ("exc1", "basic")
    assert _solve(folder, engine="fastest")[1][0] == ("exc1", "")


def test_an_unknown_engine_is_said_before_anything_starts(folder):
    out = em.start_run(folder, python=sys.executable, engine="warp")
    assert not out["ok"] and "warp" in out["error"] and "gpu" in out["error"]
    assert not (folder / "run.json").exists()
    openems = sim.get_engine("openems")
    assert openems.check("em-3d", {"nets": ["RF"], "solver_engine": "warp"}, {})
    assert not openems.check("em-3d", {"nets": ["RF"], "solver_engine": "gpu"}, {})


def test_a_folder_from_an_older_version_gets_the_current_runner(folder, monkeypatch):
    monkeypatch.setenv("FAKE_OPENEMS", "gpu")
    runner = folder / "openems_runner.py"
    runner.write_text("raise SystemExit('an old runner without --engine')\n", encoding="utf-8")
    assert _solve(folder, engine="gpu")[0]["engine"] == "GPU"
