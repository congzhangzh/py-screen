"""Closing another terminal tab with Ctrl-D ended the agent in pys's window (2026-11-14: two
tabs closed, and 2 s later the claude in the window in front ended with status 0, as it does
on Ctrl-D twice; a killed one gives 129 or 143). The presses left over reached pys as its tab
came to the front."""
from __future__ import annotations

import json
import sys
import time

import pytest

from py_screen.client import LATE, LATE_GAP, LATE_MAX, LateEOF

IN, OUT, D = b"\x1b[I", b"\x1b[O", b"\x04"


def test_only_ctrl_d_right_after_the_focus_is_dropped():
    g = LateEOF()
    assert g.feed(D, 0) == (D, 0)                        # no focus report: every key goes
    assert g.feed(b"a" + OUT + b"b", 1) == (b"ab", 0)    # reports never reach a window
    assert g.feed(D + IN + D + D, 10) == (D, 2)          # before it: for what had the focus
    assert g.feed(D, 10 + LATE - .01) == (b"", 1)
    assert g.feed(D, 10 + LATE + .1) == (b"", 1)         # the burst goes on
    assert g.feed(D, 10 + LATE + .1 + LATE_GAP) == (D, 0)        # a pause: meant for pys
    g.feed(IN, 20)
    assert g.feed(b"\x1b[<35;3;3M", 20.1) == (b"\x1b[<35;3;3M", 0)     # the mouse moved
    assert g.feed(D, 20.2) == (b"", 1)
    assert g.feed(b"ls\r", 20.3) == (b"ls\r", 0)         # someone types here now
    assert g.feed(D, 20.4) == (D, 0)
    g.feed(IN, 30)
    assert g.feed(b"\x01" + D, 30.1) == (b"\x01" + D, 0)  # the prefix, then Ctrl-D


def test_a_key_held_down_is_dropped_for_three_seconds_at_most():
    g = LateEOF()
    g.feed(IN, 0)
    sent = [i / 30 for i in range(1, 150) if g.feed(D, i / 30)[0]]
    assert LATE_MAX <= sent[0] <= LATE_MAX + .1


@pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
def test_a_late_ctrl_d_does_not_end_the_window_in_front():
    from harness import PYS, Session, Term
    sess = Session("late")
    t = Term(PYS + ["attach"], sess.env, 120, 24)

    def windows():
        return [w["wid"] for w in json.loads(sess.pys("ls", "--json"))["windows"]]
    try:
        t.wait_for("$ ")
        assert b"\x1b[?1004h" in bytes(t.raw)
        sess.pys("new", "--select")
        assert windows() == [0, 1]
        t.send(OUT)
        time.sleep(.3)
        t.send(IN + D)                                   # the tab beside pys closed
        t.send(D)
        t.wait_for("not sent: this terminal had just come to the front")
        time.sleep(.5)
        assert windows() == [0, 1] and "[I" not in t.text() and "[O" not in t.text()
        assert "Ctrl-D dropped" in (sess.dir / "server.log").read_text(encoding="utf-8")
        time.sleep(LATE)
        t.send(D)                                        # meant: the shell ends
        end = time.time() + 5
        while windows() != [0] and time.time() < end:
            time.sleep(.1)
        assert windows() == [0]
        time.sleep(1.6)                                  # past the hold after a window's end
        t.send(b"\x1dd")                                 # detached: no more focus reports
        end = time.time() + 5
        while b"\x1b[?1004l" not in bytes(t.raw) and time.time() < end:
            time.sleep(.1)
        assert b"\x1b[?1004l" in bytes(t.raw)
    finally:
        t.close()
        sess.kill()
