"""`pys status`: what a program in a window does right now, as a sign on its tab. The voice
is a button: a click mutes or unmutes through Samvada, here a small stand-in for it."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from harness import PYS, Session, Term
from py_screen import status
from py_screen.status import Status

PLAY, MUTED = "\U0001f50a", "\U0001f507"

# Samvada as a click meets it: it keeps what it was asked, and tells pys its new state.
STANDIN = """#!{py}
import os, subprocess, sys
with open(os.environ["STANDIN_LOG"], "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:3]) + " id=" + os.environ["SAMVADA_SESSION"]
            + " claude=" + os.environ.get("CLAUDE_CODE_SESSION_ID", "-") + "\\n")
if os.path.exists(os.environ["STANDIN_LOG"] + ".fail"):
    sys.exit("no such voice")
pys = [sys.executable, "-m", "py_screen", "status", "voice"]
subprocess.run(pys + (["muted", "--id", os.environ["SAMVADA_SESSION"]] if sys.argv[2] == "mute"
                      else ["--clear"]), check=True)
"""


def click(t: Term, x: int, y: int, button: int = 0) -> None:
    t.send(f"\x1b[<{button};{x + 1};{y + 1}M\x1b[<{button};{x + 1};{y + 1}m".encode())


def wait(pred, timeout: float = 10.0):
    end = time.monotonic() + timeout
    while not (v := pred()):
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)
    return v


def test_signs_and_buttons() -> None:
    sts = {"voice": Status("playing", "claude-1"), "rec": Status("on")}
    assert status.sign(sts) == PLAY                       # no sign for a kind pys doesn't know
    assert [status.hit(sts, i) for i in (-1, 0, 1, 2)] == [None, "voice", "voice", None]
    assert status.action("voice", sts["voice"])[:3] == ("samvada", "--session", "mute")
    assert status.action("voice", Status("playing")) is None      # no id: no button
    assert status.action("rec", Status("on", "x")) is None
    assert not status.ID.fullmatch("../x") and not status.ID.fullmatch("--x")
    assert status.ID.fullmatch("tty-dev-pts-3") and status.ID.fullmatch("claude-0a-9")


@pytest.fixture
def two(tmp_path):
    """A session with two windows (1 in front) and the stand-in samvada on the PATH."""
    s = Session("st")
    (tmp_path / "bin").mkdir()
    exe = tmp_path / "bin" / "samvada"
    exe.write_text(STANDIN.format(py=sys.executable), encoding="utf-8")
    exe.chmod(0o755)
    s.log = tmp_path / "log"
    s.env.update(PATH=f"{tmp_path / 'bin'}:{s.env['PATH']}", STANDIN_LOG=str(s.log),
                 CLAUDE_CODE_SESSION_ID="not-this-one")
    t = Term(PYS, s.env, cols=100, rows=24)
    try:
        t.wait_for(" 0* ")
        s.pys("new", "--select")
        t.wait_for(" 1* ")
        yield s, t
    finally:
        t.close()
        s.kill()


def win(s: Session, wid: int) -> dict:
    return next(w for w in json.loads(s.pys("ls", "--json"))["windows"] if w["wid"] == wid)


def bar(t: Term) -> str:
    return t.text().splitlines()[-1]


def test_sign_shows_and_goes(two) -> None:
    s, t = two
    s.pys("status", "--wid", "0", "voice", "playing", "--id", "k")
    t.wait_for(f" 0- {PLAY} sh")
    assert win(s, 0)["status"] == {"voice": "playing"} and win(s, 1)["status"] == {}
    assert s.pys("status", "--wid", "0") == "voice: playing\n"
    s.pys("status", "--wid", "0", "future-kind", "on")    # newer than pys: kept, no sign
    assert win(s, 0)["status"] == {"voice": "playing", "future-kind": "on"}
    assert f" 0- {PLAY} sh" in bar(t)
    s.pys("reload")                                       # kept across a brain reload
    wait(lambda: s.pys("ls", "--json", check=False) and win(s, 0)["status"])
    t.wait_for(f" 0- {PLAY} sh")
    s.pys("status", "--wid", "0", "voice", "--clear")
    t.wait_for(" 0- sh")
    for bad in (["Voice", "on"], ["voice", "a b"], ["voice", "playing", "--id", "../x"],
                ["voice", "playing", "--owner", "99999999"]):
        with pytest.raises(RuntimeError):
            s.pys("status", "--wid", "0", *bad)
    assert win(s, 0)["status"] == {"future-kind": "on"}


def test_goes_with_its_owner(two) -> None:
    s, t = two
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        s.pys("status", "--wid", "0", "voice", "playing", "--owner", str(p.pid))
        t.wait_for(PLAY)
        s.pys("status", "--wid", "0", "voice", "--clear", "--owner", str(os.getpid()))
        assert win(s, 0)["status"] == {"voice": "playing"}     # another's: not taken off
    finally:
        p.kill()
        p.wait()
    wait(lambda: win(s, 0)["status"] == {})
    t.wait_for(" 0- sh")


def test_click_mutes_and_unmutes(two) -> None:
    s, t = two
    s.pys("status", "--wid", "0", "voice", "playing", "--id", "claude-7")
    t.wait_for(PLAY)
    x = bar(t).index(PLAY)
    click(t, x + 1, 23)                                   # the sign's second cell
    t.wait_for(f" 0- {MUTED} sh")
    click(t, x, 23)
    t.wait_for(" 0- sh")
    assert s.log.read_text(encoding="utf-8").splitlines() == [
        "--session mute id=claude-7 claude=-", "--session unmute id=claude-7 claude=-"]
    assert json.loads(s.pys("ls", "--json"))["current"] == 1   # the click stayed where you are

    s.pys("status", "--wid", "0", "voice", "playing", "--id", "claude-7")
    t.wait_for(PLAY)
    (s.log.parent / "log.fail").touch()                   # it failed: said, and the sign stays
    click(t, x, 23)
    t.wait_for("samvada: no such voice")
    wait(lambda: f" 0- {PLAY} sh" in bar(t))
    click(t, bar(t).index(PLAY) - 2, 23)                  # beside the sign: the tab
    t.wait_for(f" 0* {PLAY} sh")


def test_key_and_a_full_line(two) -> None:
    s, t = two
    t.send("\x1dv")
    t.wait_for("no window's voice is playing")
    wait(lambda: " 1* " in bar(t))
    for i in range(6):                                    # more tabs than the line holds
        s.pys("title", "--wid", str(json.loads(s.pys("new"))["wid"]), f"a rather long title {i}")
    s.pys("title", "--wid", "0", "x" * 60)
    s.pys("status", "--wid", "7", "voice", "playing", "--id", "k")
    t.wait_for(f" 7 {PLAY} ")
    t.send("\x1dv")
    wait(lambda: json.loads(s.pys("ls", "--json"))["current"] == 7)
