"""What programs print by themselves is drawn OUTPUT_FPS times a second, not at each change: a
terminal that draws without a graphics card pays for each frame, however small. What you do, and
its answer, is drawn at once; nothing is lost, and no frame shows half of a redraw."""

from __future__ import annotations

import re
import sys
import threading
import time

import pytest

from harness import PYS, Session, Term
from py_screen import config, settings

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")

FRAME = b"\x1b[?2026h"
SPIN = "import sys,time\nfor i in range(100000): sys.stdout.write(f'\\rspin {i} '); sys.stdout.flush(); time.sleep(.05)"
# two halves of one redraw, 4 ms apart, five times a second
HALVES = ("import sys,time\nfor i in range(100000):\n"
          " sys.stdout.write(f'\\x1b[5;1Hleft{i:05}'); sys.stdout.flush(); time.sleep(.004)\n"
          " sys.stdout.write(f'\\x1b[9;1Hright{i:05}'); sys.stdout.flush(); time.sleep(.196)")


def start(tmp_path, tag: str, script: str | None, fps: int | None = None) -> tuple[Session, Term]:
    cfg = tmp_path / "config.py"
    cfg.write_text("WIDGETS = []\nSLOGAN = False\n" + (f"OUTPUT_FPS = {fps}\n" if fps else ""),
                   encoding="utf-8")
    sess = Session(tag)
    sess.env["PYS_CONFIG"] = str(cfg)
    t = Term(PYS + ["attach"], sess.env, 80, 24)
    t.wait_for("$ ")
    if script:
        (tmp_path / "prog.py").write_text(script, encoding="utf-8")
        sess.pys("new", sys.executable, str(tmp_path / "prog.py"))
        sess.pys("select", "1")
        t.wait_until(lambda s: "spin" in s or "right" in s)
        time.sleep(1.0)
    return sess, t


def frames(t: Term, seconds: float) -> int:
    n = [0]

    def count(data: bytes, _) -> None:
        n[0] += data.count(FRAME)
    t.on_data = count
    time.sleep(seconds)
    t.on_data = None
    return n[0]


@pytest.mark.parametrize("fps, least, most", [(None, 6, 10), (60, 15, 65)])
def test_a_busy_window_is_drawn_that_often(tmp_path, fps, least, most) -> None:
    """3 seconds of 20 changes a second (fewer on a slow machine): 9 frames, or each change."""
    sess, t = start(tmp_path, "fps", SPIN, fps)
    try:
        n = frames(t, 3.0)
        assert least <= n <= most, n
    finally:
        t.close()
        sess.kill()


def test_a_key_is_answered_at_once(tmp_path) -> None:
    """Also while another pane is busy. One frame a second, and each key goes out right after
    one: an answer that waited for the next would take the whole second, on any machine."""
    sess, t = start(tmp_path, "fpskey", SPIN, 1)
    try:
        t.send(b"\x1d-")                          # prefix -: a shell below the busy window
        t.wait_until(lambda s: s.count("$ ") >= 1)
        took, drawn = [], threading.Event()

        def frame(data: bytes, _) -> None:
            if FRAME in data:
                drawn.set()
        t.on_data = frame
        for i in range(5):
            time.sleep(1.2)                       # past KEY_LIVE: the calm speed again
            drawn.clear()
            assert drawn.wait(3)
            before = time.monotonic()
            t.send(f"k{i}".encode())
            t.wait_until(lambda s: f"k{i}" in s, 3)
            took.append(time.monotonic() - before)
        assert sorted(took)[2] < 0.5, took
    finally:
        t.close()
        sess.kill()


def test_a_new_windows_tab_shows_at_once(tmp_path) -> None:
    """It waits for no output: a window that prints nothing has its tab too."""
    sess, t = start(tmp_path, "fpsnew", None)
    try:
        sess.pys("new", "sleep", "100")
        t.wait_until(lambda s: " 1 sleep " in s.splitlines()[-1], 2)
    finally:
        t.close()
        sess.kill()


def test_the_last_output_is_drawn(tmp_path) -> None:
    sess, t = start(tmp_path, "fpslast", None)
    try:
        t.send(b"sleep 1.5; for i in 1 2 3 4 5 6 7 8 9; do echo n$i; sleep 0.03; done; echo THE-END\r")
        t.wait_until(lambda s: re.search(r"^THE-END", s, re.M) is not None, 6)
        assert "n1" in t.text() and "n9" in t.text()
    finally:
        t.close()
        sess.kill()


def test_no_frame_shows_half_of_a_redraw(tmp_path) -> None:
    sess, t = start(tmp_path, "fpshalf", HALVES)
    try:
        seen: list[tuple[str, str]] = []

        end = time.monotonic() + 5
        while time.monotonic() < end:
            seen.append(tuple(re.findall(r"(?:left|right)(\d{5})", t.text())))
            time.sleep(0.02)
        pairs = {p for p in seen if len(p) == 2}
        half = [p for p in pairs if p[0] != p[1]]
        assert len(pairs) >= 8 and len(half) <= len(pairs) // 8, (len(pairs), half)
    finally:
        t.close()
        sess.kill()


def test_the_setting(tmp_path, monkeypatch) -> None:
    cfg = tmp_path / "config.py"
    monkeypatch.setenv("PYS_CONFIG", str(cfg))
    for text, want in [("", config.OUTPUT_FPS), ("OUTPUT_FPS = 10\n", 10), ("OUTPUT_FPS = 0\n", 1),
                       ("OUTPUT_FPS = 500\n", 60)]:
        cfg.write_text(text, encoding="utf-8")
        assert config.load_config().output_fps == want
    cfg.write_text("OUTPUT_FPS = 'fast'\n", encoding="utf-8")
    assert "OUTPUT_FPS" in (config.load_config().error or "")
    assert "OUTPUT_FPS" in settings.KEYS
    # − and + go through the values the panel offers: the file keeps no other
    assert [settings.nudge("OUTPUT_FPS", v, 1) for v in (2, 3, 4, 10, 60)] == [3, 5, 5, 60, 60]
    assert [settings.nudge("OUTPUT_FPS", v, -1) for v in (60, 10, 4, 2, 1)] == [10, 5, 3, 2, 1]
