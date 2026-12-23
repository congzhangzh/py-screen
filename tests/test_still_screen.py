"""A still screen costs the terminal nothing: a client is sent only what differs from what it
last got. Any output in a hidden window used to send the whole status line again (nine rows,
six times a second, with twenty windows of agents), and a terminal that draws without a
graphics card spent a whole processor core on it."""

from __future__ import annotations

import json
import re
import sys
import time

import pytest

from harness import PYS, Session, Term
from test_mouse import wait

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")

COLS, ROWS = 80, 30
BAR = range(ROWS - 4, ROWS + 1)                   # g0, g1, g2, others, pys's own row
CONFIG = "WIDGETS = []\nSLOGAN = False\n"
TICK = "i=0; while :; do i=$((i+1)); echo tick $i; sleep 0.05; done"


def ls(sess: Session) -> dict:
    return json.loads(sess.pys("ls", "--json"))


def start(tmp_path, tag: str, config: str = CONFIG) -> tuple[Session, Term, list[int]]:
    """A shown shell that stands still, and three hidden windows in groups that print."""
    cfg = tmp_path / "config.py"
    cfg.write_text(config, encoding="utf-8")
    sess = Session(tag)
    sess.env["PYS_CONFIG"] = str(cfg)
    t = Term(PYS + ["attach"], sess.env, COLS, ROWS)
    t.wait_for("$ ")
    front = ls(sess)["current"]
    for i in range(3):
        sess.pys("new", "sh", "-c", TICK)
    wids = [w["wid"] for w in ls(sess)["windows"] if w["wid"] != front]
    for i, wid in enumerate(wids):
        sess.pys("group", "--wid", str(wid), f"g{i}")
        sess.pys("title", "--wid", str(wid), f"window number {i} of three")   # a line each
    sess.pys("select", str(front))
    wait(lambda: ls(sess)["current"] == front, what=lambda: t.text())
    t.wait_for(" g2 ")
    time.sleep(1.0)                               # the frames of all that are out
    return sess, t, wids


def sent(t: Term, seconds: float) -> bytes:
    """What the terminal is sent in the next seconds."""
    got = bytearray()
    t.on_data = lambda data, _: got.extend(data)
    time.sleep(seconds)
    t.on_data = None
    return bytes(got)


def status_rows(data: bytes) -> set[int]:
    """The rows data draws on (each row starts with its place)."""
    return {int(m) for m in re.findall(rb"\x1b\[(\d+);1H", data)}


def test_hidden_output_sends_nothing(tmp_path) -> None:
    sess, t, wids = start(tmp_path, "still")
    try:
        before = sess.pys("capture", str(wids[0]))
        got = sent(t, 3.0)
        assert sess.pys("capture", str(wids[0])) != before     # it did print
        assert got == b"", (len(got), got[:300])
    finally:
        t.close()
        sess.kill()


def test_a_title_sends_its_own_row(tmp_path) -> None:
    sess, t, wids = start(tmp_path, "stillt")
    try:
        got = bytearray()
        t.on_data = lambda data, _: got.extend(data)
        sess.pys("title", "--wid", str(wids[1]), "renamed")
        t.wait_for("renamed")
        time.sleep(0.3)
        t.on_data = None
        row = next(i for i, r in enumerate(t.text().splitlines(), 1) if "renamed" in r)
        assert row in status_rows(bytes(got))
        assert not status_rows(bytes(got)) & (set(BAR) - {row})
    finally:
        t.close()
        sess.kill()


def test_a_widget_sends_the_last_row_only(tmp_path) -> None:
    sess, t, _ = start(tmp_path, "stillw", "SLOGAN = False\n"
                       "WIDGETS = [clock('%M:%S')]\n")
    try:
        got = sent(t, 2.5)
        assert b"\x1b[%d;1H" % ROWS in got                    # it does change
        assert not status_rows(got) & (set(BAR) - {ROWS}), status_rows(got)
    finally:
        t.close()
        sess.kill()


def test_the_whole_line_comes_back_when_the_terminal_needs_it(tmp_path) -> None:
    """A second client, an overlay that closes, a redraw, a resize and a reload: each ends
    with the same status line, whole, though its rows did not change."""
    sess, t, _ = start(tmp_path, "stillr")
    guest = None
    try:
        want = t.text().splitlines()[-len(BAR):]
        assert want[0].startswith(" g0 ") and want[-1].startswith(" pys ")

        def back(what: str) -> None:
            wait(lambda: t.text().splitlines()[-len(BAR):] == want, what=lambda: (what, t.text()))

        for key, text in (("?", "keys: prefix"), ("w", " Num  Title"), ("o", "settings")):
            t.send("\x1d" + key)
            t.wait_for(text)
            t.send("q")
            t.wait_until(lambda s: text not in s)
            back(key)

        got = bytearray()
        t.on_data = lambda data, _: got.extend(data)
        t.send("\x1d\x0c")                                    # prefix C-l
        wait(lambda: set(BAR) <= status_rows(bytes(got)),
             what=lambda: status_rows(bytes(got)))
        t.on_data = None
        back("C-l")

        guest = Term(PYS + ["attach", "--guest"], sess.env, COLS, ROWS)
        wait(lambda: guest.text().splitlines()[-len(BAR):] == want, what=lambda: guest.text())
        back("guest")

        with t.lock:
            t.screen.reset()                                  # what a terminal forgot
        sess.pys("reload")
        back("reload")
    finally:
        if guest:
            guest.close()
        t.close()
        sess.kill()


def cells(t: Term) -> list:
    """The screen with its colours, and where the cursor is."""
    with t.lock:
        return [[t.screen.buffer[y][x] for x in range(COLS)] for y in range(ROWS)] + [
            (t.screen.cursor.x, t.screen.cursor.y, t.screen.cursor.hidden)]


def test_piece_by_piece_is_what_a_whole_redraw_gives(tmp_path) -> None:
    """After each kind of change the screen, sent a row at a time, is the one a redraw draws:
    nothing waits for some other window's output to be shown."""
    cfg = tmp_path / "config.py"
    cfg.write_text(CONFIG, encoding="utf-8")
    sess = Session("stillp")
    sess.env["PYS_CONFIG"] = str(cfg)
    t = Term(PYS + ["attach"], sess.env, COLS, ROWS)
    try:
        t.wait_for("$ ")
        front = str(ls(sess)["current"])
        for _ in range(3):
            sess.pys("new")                       # shells that wait: no output to help
        a, b, c = [str(w["wid"]) for w in ls(sess)["windows"] if str(w["wid"]) != front]
        sess.pys("select", front)
        steps = {
            "group": lambda: [sess.pys("group", "--wid", w, g) for w, g in ((a, "one"), (b, "two"))],
            "title": lambda: sess.pys("title", "--wid", a, "a rather long title for this window"),
            "ungroup": lambda: sess.pys("group", "--wid", b, "--clear"),
            "attn": lambda: sess.pys("attn", "ask", "--wid", b),
            "hidden title": lambda: sess.pys("send", "--enter", c, "printf '\\033]2;by itself\\007'"),
            "shown title": lambda: t.send("printf '\\033]2;%s\\007' front-title\r"),
            "status": lambda: sess.pys("status", "voice", "playing", "--wid", a),
            "select": lambda: sess.pys("select", b),
            "ends": lambda: sess.pys("send", "--enter", a, "exit"),
            "split": lambda: t.send("\x1d|"),
        }
        for what, step in steps.items():
            step()
            time.sleep(0.7)
            was, seen = cells(t), t.text()
            t.send("\x1d\x0c")                    # prefix C-l
            time.sleep(0.3)
            assert cells(t) == was, (what, seen, t.text())
            if what.endswith("title"):
                name = {"title": "a rather long", "hidden title": "by itself",
                        "shown title": "front-title"}[what]
                assert name in "\n".join(t.text().splitlines()[-6:]), (what, t.text())
    finally:
        t.close()
        sess.kill()
