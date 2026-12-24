# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 George Saliba <george.saliba@salitronic.com>
"""Updates are found, reported, and installed only when asked.

Run against real git repositories in a temporary folder: a bare upstream,
a publisher clone that pushes to it, and the user's clone that falls
behind. The reinstall, script copy and relaunch steps are recorded rather
than run.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from eda_agent import cli, updates

pytestmark = pytest.mark.skipif(shutil.which("git") is None,
                                reason="needs git")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, rel: str, text: str, title: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", title)


@pytest.fixture()
def clones(tmp_path, monkeypatch):
    for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                 ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(k, v)
    upstream = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(upstream)], check=True)
    pub = tmp_path / "pub"
    subprocess.run(["git", "clone", "-q", str(upstream), str(pub)], check=True,
                   capture_output=True)
    _git(pub, "checkout", "-q", "-b", "main")
    _commit(pub, "pyproject.toml", "[project]\nname='x'\n", "Start")
    _commit(pub, "scripts/altium/Main.pas", "v1", "Add the scripts")
    _git(pub, "push", "-q", "origin", "main")
    user = tmp_path / "user"
    subprocess.run(["git", "clone", "-q", str(upstream), str(user)], check=True,
                   capture_output=True)
    cache = tmp_path / "update_check.json"
    monkeypatch.setattr(updates, "_cache_path", lambda: cache)
    monkeypatch.setattr(updates, "repo_root", lambda: user)
    steps = []

    def fake_step(argv, cwd, timeout):
        steps.append(argv[3:] if argv[1:3] == ["-m", "eda_agent"] else argv[1:4])
        return {"ok": True, "output": ""}

    monkeypatch.setattr(updates, "_step", fake_step)
    monkeypatch.setattr(updates, "_install_works", lambda: (True, ""))
    monkeypatch.setattr(updates, "_altium_running", lambda: True)
    # Never the real launchers of the eda-agent running these tests.
    monkeypatch.setattr(updates, "_launchers", lambda: [])
    return pub, user, steps


def _publish(pub: Path, rel: str, text: str, title: str) -> None:
    _commit(pub, rel, text, title)
    _git(pub, "push", "-q", "origin", "main")


def test_an_up_to_date_clone_reports_nothing(clones):
    _, user, _ = clones
    info = updates.check(force=True)
    assert info["update_available"] is False and info["behind"] == 0
    assert updates.notice() is None


def test_new_commits_are_found_listed_and_reported(clones):
    pub, user, _ = clones
    _publish(pub, "scripts/altium/Main.pas", "v2", "Fix the bridge")
    _publish(pub, "README.md", "hi", "Say hello")
    info = updates.check(force=True)
    assert info["update_available"] is True and info["behind"] == 2
    assert info["new_commits"] == ["Say hello", "Fix the bridge"]
    news = updates.notice()
    assert news["commits_behind"] == 2
    assert "ask" in news["next_step"] and "server_update(apply=True)" in news["next_step"]
    # The check found the news, and nothing in the clone moved.
    assert (user / "scripts/altium/Main.pas").read_text() == "v1"


def test_a_recent_check_is_reused_without_the_network(clones, monkeypatch):
    _, _, _ = clones
    first = updates.check(force=True)
    fetched = []
    real = updates._git
    monkeypatch.setattr(updates, "_git", lambda root, *a, **k: (
        fetched.append(a[0]), real(root, *a, **k))[1])
    again = updates.check()
    assert again["checked_at"] == first["checked_at"]
    assert "fetch" not in fetched



def test_a_push_after_a_recent_check_is_found_within_the_day(clones):
    pub, _, _ = clones
    assert updates.check(force=True)["update_available"] is False
    _publish(pub, "README.md", "hi", "Say hello")
    # The last check is minutes old, but the branch has moved since.
    info = updates.check()
    assert info["update_available"] is True and info["new_commits"] == ["Say hello"]

def test_apply_fast_forwards_and_runs_only_the_needed_steps(clones):
    pub, user, steps = clones
    _publish(pub, "scripts/altium/Main.pas", "v2", "Fix the bridge")
    out = updates.apply()
    assert out["updated"] is True and out["commits"] == ["Fix the bridge"]
    assert (user / "scripts/altium/Main.pas").read_text() == "v2"
    # Scripts changed, dependencies did not: copy and relaunch, no pip.
    assert steps == [["install-scripts", "--force"], ["relaunch", "--restart"]]
    assert "Reconnect" in out["next_step"]
    assert updates.notice() is None


def test_changed_dependencies_reinstall(clones):
    pub, _, steps = clones
    _publish(pub, "pyproject.toml", "[project]\nname='x'\nversion='2'\n", "Bump")
    assert updates.apply()["updated"] is True
    assert steps == [["-m", "pip", "install"]]


def test_a_reinstall_that_left_nothing_installed_is_a_failed_step(clones, monkeypatch):
    pub, _, steps = clones
    monkeypatch.setattr(updates, "_install_works", lambda: (False, "No module named 'eda_agent.updates'"))
    _publish(pub, "pyproject.toml", "[project]\nname='x'\nversion='2'\n", "Bump")
    out = updates.apply()
    assert out["updated"] is True and out["failed_steps"] == ["reinstall (dependencies changed)"]
    assert steps == [["-m", "pip", "install"]] * 2      # tried once more
    said = out["steps"][0]["output"]
    assert "eda-agent is not installed (No module named 'eda_agent.updates')" in said
    assert "-m pip install -e" in said and sys.executable in said


def _pip_and_probe(monkeypatch, pip_ok, works):
    """Record the pip calls; ``works`` is what each probe of the install answers."""
    calls, answers = [], list(works)
    monkeypatch.setattr(updates, "_launchers", lambda: [])
    monkeypatch.setattr(updates, "_step", lambda argv, cwd, timeout: (
        calls.append(argv[1:5]), {"ok": pip_ok, "output": "pip said"})[1])
    monkeypatch.setattr(updates, "_install_works", lambda: (answers.pop(0), "why"))
    return calls, answers


def test_a_reinstall_asks_a_new_python_for_the_install(monkeypatch, tmp_path):
    calls, left = _pip_and_probe(monkeypatch, True, [True])
    out = updates._reinstall(tmp_path)
    assert out == {"ok": True, "output": "pip said", "python": sys.executable}
    assert calls == [["-m", "pip", "install", "-e"]] and not left


def test_a_reinstall_that_did_not_take_is_done_once_more(monkeypatch, tmp_path):
    calls, left = _pip_and_probe(monkeypatch, True, [False, True])
    out = updates._reinstall(tmp_path)
    assert out["ok"] is True and len(calls) == 2 and not left
    assert out["output"].startswith("the first install left eda-agent uninstalled; installed again")
    calls, left = _pip_and_probe(monkeypatch, True, [False, False])
    out = updates._reinstall(tmp_path)
    assert out["ok"] is False and len(calls) == 2 and not left
    assert "pip ended without an error, but eda-agent is not installed (why)" in out["output"]
    assert str(tmp_path) in out["output"]


def test_a_reinstall_pip_failed_cleanly_is_reported_as_pip_said(monkeypatch, tmp_path):
    calls, left = _pip_and_probe(monkeypatch, False, [True])
    out = updates._reinstall(tmp_path)
    assert out["ok"] is False and out["output"] == "pip said"
    assert len(calls) == 1 and not left                 # asked, and still installed


def test_a_failed_reinstall_that_took_the_install_away_is_repaired(monkeypatch, tmp_path):
    # pip stopping on a held file (WinError 32) has already uninstalled the
    # old copy; its error says nothing of that, so the install is asked for.
    calls, answers = [], [False, True]
    monkeypatch.setattr(updates, "_launchers", lambda: [])
    oks = [False, True]
    monkeypatch.setattr(updates, "_step", lambda argv, cwd, timeout: (
        calls.append(argv[1:5]), {"ok": oks.pop(0), "output": "pip said"})[1])
    monkeypatch.setattr(updates, "_install_works", lambda: (answers.pop(0), "why"))
    out = updates._reinstall(tmp_path)
    assert out["ok"] is True and len(calls) == 2 and not answers
    assert out["output"].startswith("the first install left eda-agent uninstalled; installed again")


def test_a_failed_reinstall_that_stays_uninstalled_says_how_to_repair(monkeypatch, tmp_path):
    calls, left = _pip_and_probe(monkeypatch, False, [False])
    out = updates._reinstall(tmp_path)
    assert out["ok"] is False and len(calls) == 2 and not left
    said = out["output"]
    assert said.startswith("pip said\npip failed and left eda-agent uninstalled (why)")
    assert f'"{sys.executable}" -m pip install -e "{tmp_path}"' in said


def test_the_install_is_asked_for_from_a_new_python(monkeypatch):
    ok, why = updates._install_works()                  # the install running these tests
    assert ok is True, why
    monkeypatch.setattr(updates, "_PROBE", "import eda_agent.no_such_module_here")
    ok, why = updates._install_works()
    assert ok is False and "No module named" in why
    monkeypatch.setattr(updates, "_PROBE", "import importlib.metadata as m; m.version('no-such-dist-x')")
    ok, why = updates._install_works()
    assert ok is False and "no-such-dist-x" in why


def test_no_relaunch_leaves_the_loop_and_says_so(clones):
    pub, _, steps = clones
    _publish(pub, "scripts/altium/Main.pas", "v2", "Fix the bridge")
    out = updates.apply(relaunch=False)
    assert steps == [["install-scripts", "--force"]]
    assert "relaunch --restart" in out["next_step"]
    assert "already runs the new scripts" not in out["next_step"]


@pytest.mark.parametrize("local", ["edit", "commit", "branch"])
def test_local_work_is_never_touched(clones, local):
    pub, user, steps = clones
    _publish(pub, "scripts/altium/Main.pas", "v2", "Fix the bridge")
    if local == "edit":
        (user / "scripts/altium/Main.pas").write_text("mine")
    elif local == "commit":
        _commit(user, "notes.txt", "mine", "My change")
    else:
        _git(user, "checkout", "-q", "-b", "experiment")
    head = _git(user, "rev-parse", "HEAD")
    out = updates.apply()
    assert out["updated"] is False and out["reason"]
    assert _git(user, "rev-parse", "HEAD") == head and steps == []
    if local == "edit":
        assert (user / "scripts/altium/Main.pas").read_text() == "mine"
        assert out["local_changes"] == ["scripts/altium/Main.pas"]


@pytest.fixture
def pip_package(monkeypatch):
    """Use the tested package source, independent of the host installation."""
    monkeypatch.setattr(updates, "_installer", lambda: "pip")
    monkeypatch.setattr(updates, "_from_index", lambda: False)
    monkeypatch.setattr(updates, "_installed_commit", lambda: "")


def test_a_package_install_is_told_how(monkeypatch, tmp_path, pip_package):
    monkeypatch.setattr(updates, "repo_root", lambda: None)
    monkeypatch.setattr(updates, "_cache_path", lambda: tmp_path / "c.json")
    monkeypatch.setattr(updates, "_installed_version", lambda: "0.8.0")
    monkeypatch.setattr(updates, "_published_version", lambda: "0.8.0")
    info = updates.check(force=True)
    assert info["kind"] == "package" and "pip install --upgrade" in info["how"]
    assert info["update_available"] is False and updates.notice() is None
    assert updates.apply()["updated"] is False


def test_a_package_install_hears_of_a_newer_version(monkeypatch, tmp_path, pip_package):
    monkeypatch.setattr(updates, "repo_root", lambda: None)
    monkeypatch.setattr(updates, "_cache_path", lambda: tmp_path / "c.json")
    monkeypatch.setattr(updates, "_installed_version", lambda: "0.8.1")
    monkeypatch.setattr(updates, "_published_version", lambda: "0.10.0")
    assert updates.check(force=True)["update_available"] is True
    news = updates.notice()
    assert news["latest"] == "0.10.0" and "pip install --upgrade" in news["next_step"]
    # Upgraded since the check: nothing to say.
    monkeypatch.setattr(updates, "_installed_version", lambda: "0.10.0")
    assert updates.notice() is None



def _git_package(monkeypatch, tmp_path, installed_commit, head):
    monkeypatch.setattr(updates, "_from_index", lambda: False)
    monkeypatch.setattr(updates, "_installer", lambda: "pip")
    monkeypatch.setattr(updates, "repo_root", lambda: None)
    monkeypatch.setattr(updates, "_cache_path", lambda: tmp_path / "c.json")
    monkeypatch.setattr(updates, "_installed_version", lambda: "0.8.1")
    monkeypatch.setattr(updates, "_published_version", lambda: "0.8.1")
    monkeypatch.setattr(updates, "_installed_commit", lambda: installed_commit)
    monkeypatch.setattr(updates, "_published_commit", lambda: head[0])


def test_git_install_keeps_its_commit_when_the_version_advances(monkeypatch, tmp_path):
    _git_package(monkeypatch, tmp_path, "aaa", ["bbb"])
    monkeypatch.setattr(updates, "_published_version", lambda: "0.9.0")
    monkeypatch.setattr(updates, "_published_commit",
                        lambda: pytest.fail("a newer version already answers the check"))
    info = updates.check(force=True)
    assert info["update_available"] is True
    assert updates.notice()["latest"] == "0.9.0"
    assert updates.check() == info
    monkeypatch.setattr(updates, "_installed_commit", lambda: "ccc")
    assert updates.notice() is None


def test_a_package_installed_from_git_hears_of_new_commits(monkeypatch, tmp_path):
    head = ["bbb"]
    _git_package(monkeypatch, tmp_path, "aaa", head)
    assert updates.check(force=True)["update_available"] is True
    news = updates.notice()
    assert "newer commits" in news["next_step"] and "pip install --upgrade" in news["next_step"]
    # Reinstalled at the head: nothing to say.
    monkeypatch.setattr(updates, "_installed_commit", lambda: "bbb")
    assert updates.notice() is None
    assert updates.check()["update_available"] is False


def test_a_package_check_looks_again_when_the_branch_moves(monkeypatch, tmp_path):
    head = ["aaa"]
    _git_package(monkeypatch, tmp_path, "aaa", head)
    assert updates.check(force=True)["update_available"] is False
    head[0] = "ccc"
    assert updates.check()["update_available"] is True


class _Dist:
    def __init__(self, direct_url):
        self.direct_url = direct_url

    def read_text(self, name):
        return self.direct_url if name == "direct_url.json" else None


@pytest.mark.parametrize("direct_url, from_index", [
    (None, True),                                                      # pip install eda-agent
    ('{"url": "file:///c:/eda-agent", "dir_info": {"editable": true}}', False),  # a clone
    ('{"url": "https://github.com/salitronic/eda-agent", '
     '"vcs_info": {"vcs": "git", "commit_id": "aaa"}}', False),       # git+https
    ('{"url": "file:///c:/eda-agent", "dir_info": {}}', False),        # pip install .
    ('{"url": "file:///c:/eda_agent-0.8.1-py3-none-any.whl", "archive_info": {}}', False),
])
def test_only_a_copy_from_pypi_counts_as_from_pypi(monkeypatch, direct_url, from_index):
    monkeypatch.setattr(updates.metadata, "distribution", lambda name: _Dist(direct_url))
    assert updates._from_index() is from_index


def test_a_copy_from_pypi_checks_pypi_and_upgrades_from_it(monkeypatch, tmp_path, pip_package):
    monkeypatch.setattr(updates, "repo_root", lambda: None)
    monkeypatch.setattr(updates, "_cache_path", lambda: tmp_path / "c.json")
    monkeypatch.setattr(updates, "_installed_version", lambda: "0.8.1")
    monkeypatch.setattr(updates, "_from_index", lambda: True)
    monkeypatch.setattr(updates, "_pypi_version", lambda: "0.9.0")
    monkeypatch.setattr(updates, "_published_version",
                        lambda: pytest.fail("a PyPI copy read GitHub's version"))
    info = updates.check(force=True)
    assert info["source"] == "pypi" and info["update_available"] is True
    news = updates.notice()
    assert news["latest"] == "0.9.0"
    assert "pip install --upgrade eda-agent" in news["next_step"]
    assert "git+" not in news["next_step"]


def test_a_copy_from_github_never_checks_pypi(monkeypatch, tmp_path, pip_package):
    monkeypatch.setattr(updates, "repo_root", lambda: None)
    monkeypatch.setattr(updates, "_cache_path", lambda: tmp_path / "c.json")
    monkeypatch.setattr(updates, "_installed_version", lambda: "0.8.1")
    monkeypatch.setattr(updates, "_published_version", lambda: "0.9.0")
    monkeypatch.setattr(updates, "_pypi_version",
                        lambda: pytest.fail("a GitHub copy read PyPI's version"))
    info = updates.check(force=True)
    assert info["source"] == "github" and info["update_available"] is True
    assert f"git+{updates.REPO_URL}" in updates.notice()["next_step"]

@pytest.fixture()
def fresh_delivery(monkeypatch):
    monkeypatch.setattr(updates, "_delivered", set())
    monkeypatch.setattr(updates, "_failure", None)


def test_the_news_goes_on_one_reply_per_published_version(clones, fresh_delivery):
    pub, _, _ = clones
    _publish(pub, "README.md", "hi", "Say hello")
    updates.check(force=True)
    first = updates.notice_once()
    assert first["commits_behind"] == 1 and "server_update" in first["next_step"]
    assert updates.notice_once() is None
    # ping and context still say it every time
    assert updates.notice()["commits_behind"] == 1
    _publish(pub, "README.md", "hi again", "Say it again")
    updates.check(force=True)
    assert updates.notice_once()["commits_behind"] == 2


def test_a_failed_check_is_said_once(clones, fresh_delivery, monkeypatch):
    _, user, _ = clones
    _git(user, "remote", "set-url", "origin", str(user.parent / "gone.git"))
    info = updates.check(force=True)
    assert info["update_available"] is None and info["error"]
    news = updates.notice_once()
    assert news["update_check_failed"] == info["error"]
    assert updates.notice_once() is None
    # a check that works again clears it
    _git(user, "remote", "set-url", "origin", str(user.parent / "upstream.git"))
    updates.check(force=True)
    assert updates._failure is None


def test_git_never_waits_on_a_prompt(clones):
    _, user, _ = clones
    seen = updates._git(user, "-c", "alias.p=!echo $GIT_TERMINAL_PROMPT", "p")
    assert seen == "0"


def test_a_hung_git_is_ended_with_what_it_started(clones):
    import time as _time
    _, user, _ = clones
    started = _time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        updates._git(user, "-c", "alias.h=!sleep 30", "h", timeout=1)
    # the shell and its sleep went too: left running, they hold the pipes
    # and the reader waits out its own 5 s grace
    assert _time.monotonic() - started < 5


def test_the_server_checks_again_while_it_runs(monkeypatch):
    import threading
    checks, stop = [], threading.Event()
    monkeypatch.setattr(updates, "_checks_enabled", lambda: True)
    monkeypatch.setattr(updates, "check", lambda: checks.append(1))
    monkeypatch.setattr(updates, "remove_old_launchers", lambda: 0)

    def sleep(_):
        if len(checks) >= 3:
            stop.set()
            threading.Event().wait()         # park the thread for good
    monkeypatch.setattr(updates.time, "sleep", sleep)
    updates.start_background_check()
    assert stop.wait(10) and len(checks) == 3


def test_any_tool_reply_carries_the_news():
    from mcp.types import TextContent
    from eda_agent.server import add_update_notice
    news = {"update_available": True}
    blocks = [TextContent(type="text", text='{"ok": true}')]
    out, structured = add_update_notice((blocks, {"ok": True}), news)
    assert structured == {"ok": True, "update": news}
    assert '"update"' in out[0].text and len(out) == 1
    # a reply that is not an object gets a block of its own
    out = add_update_notice([TextContent(type="text", text="plain")], news)
    assert out[0].text == "plain" and '"update"' in out[1].text
    # a reply that already says update keeps its own
    _, structured = add_update_notice(([], {"update": "mine"}), news)
    assert structured["update"] == "mine"


def test_the_server_puts_the_news_on_a_real_tool_call(monkeypatch):
    from eda_agent.server import mcp
    sent = iter([{"update_available": True}, None])
    monkeypatch.setattr(updates, "notice_once", lambda: next(sent))
    first = asyncio.run(mcp.call_tool("tool_guide", {"task": "place a via"}))
    second = asyncio.run(mcp.call_tool("tool_guide", {"task": "place a via"}))
    assert first[1]["update"] == {"update_available": True}
    assert '"update"' in first[0][0].text
    assert "update" not in second[1]


def test_ping_names_the_python_without_screen_capture(monkeypatch):
    from eda_agent.tools import application
    from eda_agent.ui import ocr
    monkeypatch.setattr(application.os, "name", "nt")
    monkeypatch.setattr(ocr, "available", lambda: False)
    text = application._screen_capture_warning()
    assert application.sys.executable in text and "Pillow" in text
    monkeypatch.setattr(ocr, "available", lambda: True)
    assert application._screen_capture_warning() is None


def test_ping_and_context_carry_the_news(monkeypatch):
    from eda_agent.tools import application

    async def reply():
        return {"success": True}

    monkeypatch.setattr(updates, "notice", lambda: {"update_available": True})
    assert asyncio.run(application._reports_update(reply)()) == {
        "success": True, "update": {"update_available": True}}
    monkeypatch.setattr(updates, "notice", lambda: None)
    assert asyncio.run(application._reports_update(reply)()) == {"success": True}


def test_the_tool_checks_unless_told_to_apply(monkeypatch):
    from eda_agent.tools.update import register_update_tools
    tools = {}

    class _Mcp:
        def tool(self):
            def deco(fn):
                tools[fn.__name__] = fn
                return fn
            return deco

    register_update_tools(_Mcp())
    calls = []
    monkeypatch.setattr(updates, "check", lambda force: calls.append(("check", force)) or {})
    monkeypatch.setattr(updates, "apply", lambda relaunch: calls.append(("apply", relaunch)) or {})
    asyncio.run(tools["server_update"]())
    asyncio.run(tools["server_update"](apply=True, relaunch=False))
    assert calls == [("check", True), ("apply", False)]


def test_the_instructions_say_to_ask_first():
    from eda_agent.server import build_server_instructions
    text = build_server_instructions()
    assert "ask; call server_update(apply=True) only" in text.replace("\n", " ")


def test_the_cli_shows_and_asks(clones, capsys, monkeypatch):
    pub, user, steps = clones
    _publish(pub, "README.md", "hi", "Say hello")
    assert cli.cmd_update_apply(check_only=True) == 0
    assert "Say hello" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.cmd_update_apply() == 1           # no terminal and no --yes
    assert (user / "README.md").exists() is False
    assert cli.cmd_update_apply(assume_yes=True) == 0
    assert (user / "README.md").read_text() == "hi"


@pytest.fixture()
def running_launcher(tmp_path, monkeypatch):
    """A launcher held open the way a running server holds eda-agent.exe."""
    if os.name != "nt":
        pytest.skip("the launcher lock is Windows'")
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    exe = scripts / "eda-agent.exe"
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE", exe)
    proc = subprocess.Popen([str(exe), "-n", "30", "127.0.0.1"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    monkeypatch.setattr(updates, "_launchers", lambda: [exe] if exe.exists() else [])
    yield exe, proc
    proc.kill()
    proc.wait()


def _fake_pip(exe: Path, ok: bool):
    def step(argv, cwd, timeout):
        if not ok:
            return {"ok": False, "output": "pip failed"}
        exe.write_bytes(b"new launcher")       # what pip writes
        return {"ok": True, "output": ""}
    return step


def test_a_reinstall_writes_the_launcher_a_server_is_running(running_launcher, monkeypatch, tmp_path):
    exe, _ = running_launcher
    with pytest.raises(PermissionError):
        exe.write_bytes(b"x")                   # the WinError 32 an update hit
    monkeypatch.setattr(updates, "_step", _fake_pip(exe, ok=True))
    assert updates._reinstall(tmp_path)["ok"] is True
    assert exe.read_bytes() == b"new launcher"
    assert len(list(exe.parent.glob("eda-agent.exe.old-*"))) == 1


def test_a_failed_reinstall_puts_the_launcher_back(running_launcher, monkeypatch, tmp_path):
    exe, _ = running_launcher
    before = exe.read_bytes()
    monkeypatch.setattr(updates, "_step", _fake_pip(exe, ok=False))
    assert updates._reinstall(tmp_path)["ok"] is False
    assert exe.read_bytes() == before
    assert not list(exe.parent.glob("*.old-*"))


def test_a_set_aside_launcher_goes_once_nothing_holds_it(running_launcher, monkeypatch, tmp_path):
    exe, proc = running_launcher
    monkeypatch.setattr(updates, "_step", _fake_pip(exe, ok=True))
    updates._reinstall(tmp_path)
    assert updates.remove_old_launchers() == 0          # the server still runs it
    proc.kill()
    proc.wait()
    assert updates.remove_old_launchers() == 1
    assert not list(exe.parent.glob("*.old-*")) and exe.exists()


def test_a_launcher_held_open_is_not_reinstalled_over(running_launcher, monkeypatch, tmp_path):
    """The failure of 2026-11-15, seeded: the launcher is held open as a
    file (the way Python holds the zip it ran), so it cannot be renamed,
    and `pip install -e` would uninstall eda-agent and then stop on it."""
    exe, _ = running_launcher
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\n'
        'dependencies = ["numpy>=1", "pywin32; sys_platform == \'win32\'"]\n',
        encoding="utf-8")
    before = exe.read_bytes()
    calls = []
    monkeypatch.setattr(updates, "_step", lambda argv, cwd, timeout: (
        calls.append(argv[1:]), {"ok": True, "output": ""})[1])
    monkeypatch.setattr(updates, "_install_works", lambda: (True, ""))
    with open(exe, "rb"):
        with pytest.raises(PermissionError):
            exe.rename(exe.with_name("moved.exe"))      # the WinError 32 the update hit
        out = updates._reinstall(tmp_path)
    assert calls == [["-m", "pip", "install", "numpy>=1", "pywin32; sys_platform == 'win32'"]]
    assert out["ok"] is True
    assert "eda-agent.exe is in use" in out["note"] and "-m pip install -e" in out["note"]
    assert exe.read_bytes() == before and not list(exe.parent.glob("*.old-*"))


def test_a_held_launcher_with_eda_agent_gone_is_a_failed_step(running_launcher, monkeypatch, tmp_path):
    exe, _ = running_launcher
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    monkeypatch.setattr(updates, "_step", lambda *a: pytest.fail("nothing to install"))
    monkeypatch.setattr(updates, "_install_works", lambda: (False, "No module named eda_agent"))
    with open(exe, "rb"):
        out = updates._reinstall(tmp_path)
    assert out["ok"] is False and "No module named eda_agent" in out["output"]
    assert "-m pip install -e" in out["output"]


def _zip_launcher(path: Path, body: str) -> None:
    """A stand-in for pip's eda-agent.exe: a zip whose __main__ Python runs."""
    import zipfile

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("__main__.py", body)


@pytest.mark.parametrize("import_eda_agent", [False, True])
def test_a_process_started_from_the_launcher_lets_go_of_it(tmp_path, import_eda_agent):
    """What held eda-agent.exe: Python runs the launcher as a zip on
    sys.path, and the first importlib.metadata lookup keeps that zip open.
    Without eda_agent's import the file stays held; with it, it moves."""
    if os.name != "nt":
        pytest.skip("the launcher lock is Windows'")
    exe = tmp_path / "eda-agent.exe"
    _zip_launcher(exe, (
        ("import eda_agent\n" if import_eda_agent else "")
        + "import importlib.metadata as m, sys\n"
          "m.version('eda-agent')\n"
          "print('ready', flush=True)\n"
          "sys.stdin.read()\n"))
    src = str(Path(updates.__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
    proc = subprocess.Popen([sys.executable, str(exe)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, env=env, text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        try:
            exe.rename(exe.with_name("moved.exe"))
            moved = True
        except PermissionError:
            moved = False
        assert moved is import_eda_agent
    finally:
        proc.kill()
        proc.wait()


# ---- a current clone with stale scripts --------------------------------
#
# The apply half opened by asking whether the CLONE was behind, and
# returned "eda-agent is up to date" when it was not. The scripts Altium
# loads are a separate copy, so that answered the wrong question: the
# clone reaches new code by a merge, a branch switch or a local commit
# as well as by a pull, and every one of those leaves nothing to pull
# and the deployed copy stale. The obvious order was the worst case --
# `git pull`, then `update --yes` -- because the pull had just made the
# clone current, so the scripts were never copied at all.


def _no_update_available(monkeypatch, differing):
    from eda_agent.diag import update as diag_update

    monkeypatch.setattr(updates, "check",
                        lambda force=True: {"update_available": False})
    monkeypatch.setattr(diag_update, "gather_state",
                        lambda **kw: {"scripts_differ": list(differing)})


def test_a_current_clone_with_stale_scripts_still_deploys(monkeypatch, capsys):
    done = []
    _no_update_available(monkeypatch, ["StatusForm.pas", "Altium_MCP.pas"])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: done.append(force) or 0)
    monkeypatch.setattr(cli, "cmd_relaunch", lambda **kw: 0)

    assert cli.cmd_update_apply(assume_yes=True) == 0
    assert done == [True], "the scripts were not copied"
    assert "StatusForm.pas" in capsys.readouterr().out


def test_nothing_stale_anywhere_copies_nothing(monkeypatch, capsys):
    """The guard on the other side: this must not start redeploying on
    every run of a machine that is up to date."""
    done = []
    _no_update_available(monkeypatch, [])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: done.append(force) or 0)

    assert cli.cmd_update_apply(assume_yes=True) == 0
    assert done == []
    assert "up to date" in capsys.readouterr().out


def test_check_only_names_the_stale_scripts_without_copying(monkeypatch, capsys):
    done = []
    _no_update_available(monkeypatch, ["StatusForm.pas"])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: done.append(force) or 0)

    assert cli.cmd_update_apply(check_only=True) == 0
    assert done == []
    assert "StatusForm.pas" in capsys.readouterr().out


def test_without_yes_and_without_a_terminal_it_refuses_rather_than_copies(
        monkeypatch, capsys):
    """Copying under a running Altium is a real action, so it needs the
    same consent the package update needs."""
    done = []
    _no_update_available(monkeypatch, ["StatusForm.pas"])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: done.append(force) or 0)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    assert cli.cmd_update_apply() == 1
    assert done == []


def test_a_failed_copy_is_reported_rather_than_called_a_deploy(
        monkeypatch, capsys):
    _no_update_available(monkeypatch, ["StatusForm.pas"])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: 1)
    monkeypatch.setattr(cli, "cmd_relaunch", lambda **kw: 0)

    assert cli.cmd_update_apply(assume_yes=True) == 1


def test_the_loop_is_restarted_so_altium_compiles_what_was_copied(monkeypatch):
    """A copy Altium never reloads changes nothing a caller can see."""
    done = []
    _no_update_available(monkeypatch, ["StatusForm.pas"])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: 0)
    monkeypatch.setattr(cli, "cmd_relaunch",
                        lambda **kw: done.append(kw) or 0)
    monkeypatch.setattr(cli.sys, "platform", "win32")

    assert cli.cmd_update_apply(assume_yes=True) == 0
    assert done and done[0].get("restart") is True


def test_no_relaunch_leaves_the_running_loop_alone(monkeypatch):
    done = []
    _no_update_available(monkeypatch, ["StatusForm.pas"])
    monkeypatch.setattr(cli, "cmd_install_scripts",
                        lambda dest=None, force=False: 0)
    monkeypatch.setattr(cli, "cmd_relaunch", lambda **kw: done.append(kw) or 0)
    monkeypatch.setattr(cli.sys, "platform", "win32")

    assert cli.cmd_update_apply(assume_yes=True, relaunch=False) == 0
    assert done == []
@pytest.mark.parametrize("prefix, says", [
    (r"D:\tools\pipx\venvs\eda-agent", "pipx upgrade eda-agent"),
    ("/home/u/.local/share/pipx/venvs/eda-agent", "pipx upgrade eda-agent"),
    (r"D:\tools\uv\tools\eda-agent", "uv tool upgrade eda-agent"),
    ("/home/u/.local/share/uv/tools/eda-agent", "uv tool upgrade eda-agent"),
    (r"C:\Python312", "python -m pip install --upgrade eda-agent"),
])
def test_a_tool_install_is_told_to_upgrade_with_its_own_tool(monkeypatch, prefix, says):
    monkeypatch.setattr(updates.sys, "prefix", prefix)
    assert says in updates._upgrade_how(from_index=True)


@pytest.mark.parametrize("info, expected", [
    ({"kind": "package", "update_available": True, "installed": "0.1.0",
      "latest": "0.2.0", "how": "update it with: uv tool upgrade eda-agent"},
     ["0.2.0", "0.1.0", "uv tool upgrade eda-agent"]),
    ({"kind": "package", "update_available": True, "installed": "0.1.0",
      "latest": "0.1.0", "how": "update it with: uv tool upgrade eda-agent"},
     ["newer commits", "uv tool upgrade eda-agent"]),
])
def test_cmd_update_handles_package_install(monkeypatch, capsys, info, expected):
    from eda_agent import cli
    monkeypatch.setattr(updates, "check", lambda force=True: info)
    # In this fork cmd_update is the report; the apply half reads check().
    assert cli.cmd_update_apply() == 0
    out = capsys.readouterr().out
    for piece in expected:
        assert piece in out
