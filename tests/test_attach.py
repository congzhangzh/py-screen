"""A claude started outside pys goes on in a window (pys-agents attach, 2026-12-16): the
window waits until it ends, then resumes its session, in its folder, with its flags."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from py_screen.agents import attach, claude
from test_agents import run, setup, wait

posix = pytest.mark.skipif(os.name != "posix", reason="the pty harness is POSIX-only")


def outside(sess, tmp_path, *flags):
    """The stand-in claude, in no window."""
    d = tmp_path / "work"
    d.mkdir(exist_ok=True)
    p = subprocess.Popen(["claude", *flags], cwd=d, env=sess.env, stdout=subprocess.DEVNULL,
                         executable=str(tmp_path / "bin" / "claude"))
    f = tmp_path / "claude" / "sessions" / f"{p.pid}.json"
    wait(f.exists)
    return p, wait(lambda: json.loads(f.read_text(encoding="utf-8") or "null"))


def agents(sess):
    return json.loads(run(sess, "listing", "--json").stdout)


def windows(sess):
    return json.loads(sess.pys("ls", "--json"))["windows"]


@posix
def test_attach_waits_then_resumes_in_a_window(tmp_path):
    sess = setup(tmp_path, "attach")
    p, s = outside(sess, tmp_path, "--model", "m1", "--name", "by-accident")
    try:
        out = run(sess, "listing", "attach", "by-accident", "--group", "product-a").stdout
        w, = [w for w in windows(sess) if str(p.pid) in w["cmd"]]
        assert f"window {w['wid']} waits" in out and "/exit" in out
        assert w["group"] == "product-a" and w["agent_title"] == "↺by-accident"
        time.sleep(1)
        assert [a["pid"] for a in agents(sess)] == [p.pid]        # never two on one session
        assert f"window {w['wid']} waits" in run(sess, "listing", "attach", str(p.pid)).stdout
        assert len([x for x in windows(sess) if str(p.pid) in x["cmd"]]) == 1     # one waits

        p.terminate()                                             # /exit, or its terminal closed
        p.wait()
        a, = wait(lambda: [a for a in agents(sess) if a["window"] == w["wid"]])
        assert a["session"] == s["sessionId"] and a["cwd"] == s["cwd"] and a["pid"] != p.pid
        line = " ".join(subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(a["pid"])], text=True,
                                       capture_output=True, encoding="utf-8").stdout.split())
        assert line.endswith(f"--model m1 --name by-accident --resume {s['sessionId']}")
        assert "in pys already" in run(sess, "listing", "attach", a["session"]).stdout
    finally:
        p.kill()
        p.wait()
        sess.kill()


@posix
def test_attach_goes_on_with_the_session_it_had_last_and_starts_fresh_without_one(tmp_path):
    sess = setup(tmp_path, "attach2")
    p, s = outside(sess, tmp_path, "--model", "m1")
    f = tmp_path / "claude" / "sessions" / f"{p.pid}.json"
    try:
        run(sess, "listing", "attach", str(p.pid))
        w, = [w for w in windows(sess) if str(p.pid) in w["cmd"]]
        wait(lambda: "waiting for the claude" in sess.pys("capture", str(w["wid"])))
        f.write_text(json.dumps({**s, "sessionId": "after-clear-no-transcript"}), encoding="utf-8")
        time.sleep(1)
        p.terminate()
        p.wait()
        a, = wait(lambda: [a for a in agents(sess) if a["window"] == w["wid"]])
        assert a["session"] not in (s["sessionId"], "after-clear-no-transcript")
        assert "going on: claude --model m1\n" in sess.pys("capture", str(w["wid"]))
    finally:
        p.kill()
        p.wait()
        sess.kill()


def test_who_is_meant(monkeypatch):
    live = {11: {"sessionId": "abcdef12-1", "name": "one"},
            12: {"sessionId": "abcdef12-2", "name": "Two"}, 13: {"sessionId": "ffff", "name": "one"}}
    assert attach.find("two", live)[0] == 12 and attach.find("11", live)[0] == 11
    assert attach.find("abcdef12-2", live)[0] == 12
    for who, why in (("one", "2 sessions match"), ("abcdef12", "2 sessions"), ("abc", "no such")):
        pid, said = attach.find(who, live)
        assert pid is None and why in said
    monkeypatch.setattr(claude, "agent_above", lambda pid: None)
    assert attach.find(None, live)[0] is None


def test_a_server_started_from_a_claude_does_not_get_its_variables(monkeypatch):
    """Every window would inherit them: a claude there would take itself for a child."""
    for k in [k for k in os.environ if k.startswith("CLAUDE")]:
        monkeypatch.delenv(k)
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE,
                         env=dict(os.environ, CLAUDE_CONFIG_DIR="mine"))
    try:
        monkeypatch.setenv("CLAUDECODE", "1")
        monkeypatch.setenv("CLAUDE_CODE_MESSAGING_TOKEN", "secret")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", "mine")
        monkeypatch.setenv("KEPT", "yes")
        env = wait(lambda: (e := attach.own_env(p.pid)).get("CLAUDE_CONFIG_DIR") and e)
        assert env["CLAUDE_CONFIG_DIR"] == "mine" and env["KEPT"] == "yes"
        assert "CLAUDECODE" not in env and "CLAUDE_CODE_MESSAGING_TOKEN" not in env
    finally:
        p.communicate(b"\n")
