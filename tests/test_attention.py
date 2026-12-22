"""A window that wants you: its app's bell or notification, or `pys attn` (a Claude hook),
marks its tab; switching to it clears the mark; the window in front of you is never marked."""
from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest

from py_screen import term
from py_screen.agents import attn
from py_screen.brain import Window
from py_screen.screen import notifies

# (bytes the app writes, whether they ask for attention)
CASES = [
    (b"hi\x07", True),                            # a bell
    (b"plain text", False),
    (b"\x1b]0;title\x07", False),                 # the BEL that ends an OSC is no bell
    (b"\x1b]2;title\x1b\\", False),
    (b"\x1b]9;build done\x07", True),             # iTerm2's notification
    (b"\x1b]9;4;1;50\x07", False),                # ConEmu's progress bar
    (b"\x1b]9;9;/home/u\x1b\\", False),           # ConEmu's folder, at every prompt
    (b"\x1b]777;notify;Claude;waits\x07", True),  # urxvt, VTE, Ghostty
    (b"\x1b]777;preexec\x07", False),
    (b"\x1b]52;c;aGk=\x07", False),               # a copy, not a call
]


@pytest.mark.parametrize("engine", sorted(term.ENGINES))
@pytest.mark.parametrize("data,alert", CASES)
def test_engines_see_bells_and_notifications(engine, data, alert) -> None:
    t = term.ENGINES[engine](40, 5, 10)
    t.feed(data)
    assert t.take_alert() is alert
    assert t.take_alert() is False                # taken once


@pytest.mark.parametrize("engine", sorted(term.ENGINES))
@pytest.mark.parametrize("data,alert", [c for c in CASES if c[0].startswith(b"\x1b]")])
def test_a_notification_cut_at_every_byte(engine, data, alert) -> None:
    for cut in range(1, len(data)):
        t = term.ENGINES[engine](40, 5, 10)
        t.feed(data[:cut])
        t.feed(data[cut:])
        assert t.take_alert() is alert, cut


def test_notifies() -> None:
    assert notifies(9, "done") and notifies(9, "4 builds done")
    assert not notifies(9, "") and not notifies(9, "4") and not notifies(9, "12;x")
    assert notifies(777, "notify") and notifies(777, "notify;a;b")
    assert not notifies(777, "notifyx") and not notifies(52, "c;aGk=")


def test_a_replayed_bell_rings_no_more() -> None:
    """After a brain restart the keeper replays old output: its bells were seen before."""
    w = Window.new(0, 1, ["/bin/sh"], 40, 5)
    w.pending += b"old\x07"
    w.noack = len(w.pending)
    w.parse(len(w.pending))
    assert not w.alert
    w.pending += b"new\x07"
    w.parse(len(w.pending))
    assert w.alert


def test_the_claude_hook_events() -> None:
    assert attn.level_of({"hook_event_name": "Notification", "message": "Claude needs your "
                          "permission to use Bash", "notification_type": "permission_prompt"}) \
        == ("ask", "Claude needs your permission to use Bash")
    assert attn.level_of({"hook_event_name": "Notification",
                          "notification_type": "idle_prompt"}) is None
    assert attn.level_of({"hook_event_name": "Stop"}) == ("done", "turn ended")
    assert attn.level_of({"hook_event_name": "UserPromptSubmit"}) == (None, "")
    assert attn.level_of({"hook_event_name": "SessionEnd"}) == (None, "")
    assert attn.level_of({"hook_event_name": "PreToolUse"}) is None


@pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
def test_marks_on_the_status_line() -> None:
    from harness import PYS, Session, Term
    sess = Session("attn", shell="/bin/sh")
    t = Term(PYS + ["attach"], sess.env)
    try:
        t.wait_for("$ ")
        first = json.loads(sess.pys("ls", "--json"))["current"]
        other = json.loads(sess.pys("new"))["wid"]

        def mark(wid):
            return next(w for w in json.loads(sess.pys("ls", "--json"))["windows"]
                        if w["wid"] == wid)["attn"]

        # pys attn on a window behind: marked, and its tab says so
        sess.pys("attn", "ask", "--wid", str(other), "--why", "a test")
        assert mark(other) == "ask"
        assert sess.pys("attn", "--wid", str(other)).strip() == "ask: a test"
        t.wait_for(f" {other}! ")
        # the window in front of you is never marked
        r = subprocess.run(PYS + ["attn", "done", "--wid", str(first)], env=sess.env,
                           capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
        assert r.returncode == 0 and "looking at" in r.stderr and mark(first) is None
        # a bell in a window behind marks it by itself
        sess.pys("attn", "--clear", "--wid", str(other))
        assert mark(other) is None
        sess.pys("send", "--enter", str(other), "printf '\\a'")
        deadline = time.monotonic() + 10
        while mark(other) != "ask" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert mark(other) == "ask"
        # the Claude hook, as Claude runs it in that window
        env = dict(sess.env, PYS_WINDOW=str(other), PYS_SESSION=str(sess.dir))
        hook = [sys.executable, "-m", "py_screen.agents.attn"]
        for event, want in (("UserPromptSubmit", None), ("Stop", "done")):
            subprocess.run(hook, env=env, input=json.dumps({"hook_event_name": event}),
                           text=True, timeout=15, check=True, encoding="utf-8", errors="replace")
            assert mark(other) == want
        # prefix ! goes to it, and that clears it
        t.send(b"\x1d!")
        deadline = time.monotonic() + 10
        while json.loads(sess.pys("ls", "--json"))["current"] != other \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        assert json.loads(sess.pys("ls", "--json"))["current"] == other
        assert mark(other) is None
    finally:
        t.close()
        sess.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
def test_an_ask_outlives_the_stop_hook() -> None:
    """An agent that ends its turn on a question marks itself ask; the Stop hook's done
    right after must not turn it green. The next prompt clears it; a done alone still marks."""
    from harness import PYS, Session, Term
    sess = Session("attnask", shell="/bin/sh")
    t = Term(PYS + ["attach"], sess.env)
    try:
        t.wait_for("$ ")
        other = json.loads(sess.pys("new"))["wid"]

        def mark(wid):
            return next(w for w in json.loads(sess.pys("ls", "--json"))["windows"]
                        if w["wid"] == wid)["attn"]

        env = dict(sess.env, PYS_WINDOW=str(other), PYS_SESSION=str(sess.dir))
        hook = [sys.executable, "-m", "py_screen.agents.attn"]

        def event(name):
            subprocess.run(hook, env=env, input=json.dumps({"hook_event_name": name}),
                           text=True, timeout=15, check=True, encoding="utf-8", errors="replace")

        sess.pys("attn", "ask", "--wid", str(other), "--why", "go for the release?")
        event("Stop")
        assert mark(other) == "ask"
        assert sess.pys("attn", "--wid", str(other)).strip() == "ask: go for the release?"
        event("UserPromptSubmit")                     # the user answered: cleared
        assert mark(other) is None
        event("Stop")                                 # a turn that asks nothing: green
        assert mark(other) == "done"
        sess.pys("attn", "ask", "--wid", str(other))  # an ask still outranks a done
        assert mark(other) == "ask"
    finally:
        t.close()
        sess.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
def test_a_reporting_agents_bell_is_no_request(tmp_path) -> None:
    """Claude Code sends a notification 60 s after each turn, as a reminder. Its hook had said
    done; pys turned that red. While the agent that reports runs, its bell marks nothing, and once
    it is gone the window's bell counts again. A bell never takes a request's own words."""
    from harness import PYS, Session, Term
    sess = Session("attnbell", shell="/bin/sh")
    t = Term(PYS + ["attach"], sess.env)
    agent = None
    try:
        t.wait_for("$ ")
        other = json.loads(sess.pys("new"))["wid"]

        def win():
            return next(w for w in json.loads(sess.pys("ls", "--json"))["windows"]
                        if w["wid"] == other)

        def ring(n):                              # and wait until pys has read it
            sess.pys("send", "--enter", str(other), f"printf '\\a'; echo rang-$(({n}+0))")
            deadline = time.monotonic() + 10
            while f"rang-{n}" not in sess.pys("capture", str(other)).splitlines():
                assert time.monotonic() < deadline
                time.sleep(0.05)

        # a stand-in claude: a process with a session file, whose child runs the hook
        code = ("import os, subprocess, sys\n"
                "for name in sys.stdin:\n"
                "    subprocess.run([sys.executable, '-m', 'py_screen.agents.attn'], text=True,\n"
                "                   input='{\"hook_event_name\": \"%s\"}' % name.strip(),\n"
                "                   encoding='utf-8')\n"
                "    print('told', flush=True)\n")
        env = dict(sess.env, PYS_WINDOW=str(other), PYS_SESSION=str(sess.dir),
                   CLAUDE_CONFIG_DIR=str(tmp_path))
        agent = subprocess.Popen([sys.executable, "-c", code], env=env, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        (tmp_path / "sessions").mkdir()
        (tmp_path / "sessions" / f"{agent.pid}.json").write_text(
            json.dumps({"sessionId": "s", "pid": agent.pid}), encoding="utf-8")

        def hook(name):
            agent.stdin.write(name + "\n")
            agent.stdin.flush()
            assert agent.stdout.readline() == "told\n"

        hook("Stop")
        assert win()["attn"] == "done"
        ring(1)
        assert win()["attn"] == "done"            # was: ask, "bell"
        sess.pys("attn", "--clear", "--wid", str(other))      # you looked, and went away
        ring(2)
        assert win()["attn"] is None
        sess.pys("reload")                        # still known to a new brain
        deadline = time.monotonic() + 10
        while not sess.pys("ls", "--json", check=False):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        ring(3)
        assert win()["attn"] is None
        sess.pys("attn", "ask", "--why", "which one?", "--wid", str(other))
        agent.kill()
        agent.wait()
        ring(4)
        assert (win()["attn"], win()["attn_why"]) == ("ask", "which one?")
        sess.pys("attn", "--clear", "--wid", str(other))
        ring(5)                                   # no agent now: a bell is all there is
        assert (win()["attn"], win()["attn_why"]) == ("ask", "bell")
    finally:
        if agent and agent.poll() is None:
            agent.kill()
        t.close()
        sess.kill()


def test_the_hook_outside_pys_does_nothing() -> None:
    env = {k: v for k, v in __import__("os").environ.items()
           if k not in ("PYS_WINDOW", "PYS_SESSION")}
    r = subprocess.run([sys.executable, "-m", "py_screen.agents.attn"], env=env,
                       input='{"hook_event_name": "Stop"}', capture_output=True, text=True,
                       timeout=15, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""


def test_setup_adds_the_hooks_once(tmp_path) -> None:
    from test_setup import setup
    claude = tmp_path / "claude"
    claude.mkdir()
    (claude / "settings.json").write_text(json.dumps({"hooks": {"Stop": [
        {"hooks": [{"type": "command", "command": "echo mine"}]}]}}), encoding="utf-8")
    setup(tmp_path, "--yes")
    s = json.loads((claude / "settings.json").read_text(encoding="utf-8"))
    for event in attn.EVENTS:
        cmds = [h["command"] for g in s["hooks"][event] for h in g["hooks"]]
        assert sum(attn.MARK in c for c in cmds) == 1, event
    assert [h["command"] for h in s["hooks"]["Stop"][0]["hooks"]] == ["echo mine"]   # kept
    assert "runs this install already" in setup(tmp_path, "--yes")
