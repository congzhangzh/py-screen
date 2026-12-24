"""What programs print by themselves is drawn OUTPUT_FPS times a second, not at each change: a
terminal that draws without a graphics card pays for each frame, however small. What you do, and
its answer, is drawn at once; nothing is lost, and no frame shows half of a redraw."""

from __future__ import annotations

import re
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from harness import PYS, Session, Term
from py_screen import brain, config, settings

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")

FRAME = b"\x1b[?2026h"
SPIN = "import sys,time\nfor i in range(100000): sys.stdout.write(f'\\rspin {i} '); sys.stdout.flush(); time.sleep(.05)"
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


class Clock:
    """The brain's frame planning on a clock of our own: no machine is too slow for it. It is
    the loop too (call_soon, call_later), and render only notes when it drew and what the
    programs had written by then."""

    def __init__(self, monkeypatch, fps: int) -> None:
        self.now, self.todo, self.n = 1000.0, [], 0
        self.wrote, self.frames = 0, []           # what is on the screen model; (when, what)
        monkeypatch.setattr(brain.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(brain.asyncio, "get_running_loop", lambda: self)
        b = self.b = brain.Brain.__new__(brain.Brain)
        b.render_handle, b.render_due, b.last_render = None, 0.0, 0.0
        b.last_output = b.last_key = 0.0
        b.cfg = SimpleNamespace(output_fps=fps)
        b.render = self.render

    def render(self) -> None:
        self.b.render_handle, self.b.last_render = None, self.now
        self.frames.append((self.now, self.wrote))

    def call_later(self, wait: float, f):
        self.n += 1
        h = SimpleNamespace(at=self.now + wait, n=self.n, f=f)
        h.cancel = lambda: self.todo.remove(h)
        self.todo.append(h)
        return h

    def call_soon(self, f):
        return self.call_later(0, f)

    def until(self, t: float) -> None:
        while due := [h for h in self.todo if h.at <= t]:
            h = min(due, key=lambda h: (h.at, h.n))
            self.todo.remove(h)
            self.now = max(self.now, h.at)
            h.f()
        self.now = t

    def output(self, t: float, what: int) -> None:
        """A shown window's output is parsed at t."""
        self.until(t)
        self.wrote, self.b.last_output = what, t
        self.b.schedule_output()


@pytest.mark.parametrize("fps, frames", [(3, 9), (5, 15), (60, 60)])
def test_a_busy_window_is_drawn_that_often(monkeypatch, fps, frames) -> None:
    c = Clock(monkeypatch, fps)
    for i in range(60):                           # 20 changes a second, 3 seconds
        c.output(1000 + i * 0.05, i)
    c.until(1004)
    assert abs(len(c.frames) - frames) <= 1, len(c.frames)
    assert c.frames[-1][1] == 59                  # the last change is drawn


def test_no_frame_shows_half_of_a_redraw(monkeypatch) -> None:
    c = Clock(monkeypatch, 3)
    for i in range(50):                           # two halves 4 ms apart, 5 redraws a second
        c.output(1000 + i * 0.2, 2 * i + 1)
        c.output(1000 + i * 0.2 + 0.004, 2 * i + 2)
    c.until(1011)
    assert len(c.frames) > 20 and all(what % 2 == 0 for _, what in c.frames), c.frames


def test_a_flood_is_drawn_too(monkeypatch) -> None:
    """Output that never pauses: a frame waits OUTPUT_PAUSE_MAX for it, no longer."""
    c = Clock(monkeypatch, 3)
    for i in range(1000):
        c.output(1000 + i * 0.002, i)
    gaps = [b[0] - a[0] for a, b in zip(c.frames, c.frames[1:])]
    assert len(gaps) >= 4 and max(gaps) < 1 / 3 + brain.OUTPUT_PAUSE_MAX + 0.02, gaps


def test_a_key_breaks_the_wait(monkeypatch) -> None:
    c = Clock(monkeypatch, 3)
    c.output(1000.0, 1)
    c.output(1000.1, 2)                           # planned for 1000.33
    c.until(1000.12)
    c.b.last_key = c.now
    c.output(1000.13, 3)                          # the key's answer
    c.until(1000.15)
    assert c.frames[-1][1] == 3, c.frames


def test_a_real_busy_window_is_calm(tmp_path) -> None:
    """The same end to end: 20 changes a second reach the terminal as 3 frames a second."""
    sess, t = start(tmp_path, "fps", SPIN)
    try:
        assert 1 <= frames(t, 3.0) <= 10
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
