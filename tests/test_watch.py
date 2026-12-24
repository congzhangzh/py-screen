"""Watching what another program runs (prefix W, ◉): the list, a window of it, and that it is
read only: nothing typed, clicked, pasted or sent reaches the program that shows it, and what
that one prints can't do more than show text."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from harness import PYS, Session, Term
from py_screen import watch
from test_groups import ls
from test_mouse import click, wait

posix = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")

# A source. Its `show` tries to hear the user, on its stdin and on a terminal, and logs it.
SOURCE = r'''
import json, os, sys, time
log = open(sys.argv[1], "a", encoding="utf-8", buffering=1)
if sys.argv[2] == "list":
    print(json.dumps({"id": "7", "name": "nightly \x1b[31mtests", "state": "running"}))
    print("not json")
    print(json.dumps({"id": "--kill", "name": "an option"}))
    print(json.dumps({"id": "8", "name": "second one", "state": "ended"}))
    sys.exit()
print("SHOWING", sys.argv[3], "\x1b]52;c;c3RvbGVu\x07\x1b]0;evil title\x07\x1b[2Jplain", flush=True)
log.write("pid %d\n" % os.getpid())
log.write("stdin %r\n" % sys.stdin.read())
try:
    os.open("/dev/tty", os.O_RDWR)
    log.write("tty opened\n")
except OSError:
    log.write("no tty\n")
if sys.argv[3] == "8":
    sys.exit()
while True:
    time.sleep(0.1)
    print(".", end="", flush=True)
'''


def test_clean_keeps_text_and_colours_only():
    evil = "a\x1b[31mb\x1b[0m\x1b]52;c;QQ==\x07c\x1b[2J\x1b[6nd\x9b5me\x1bcf\x1bP1$q\x1b\\\r\n\tg"
    assert watch.clean(evil) == "a\x1b[31mb\x1b[0mcd5mef\n\tg"
    for n in range(1, 9):                                 # however it is cut
        c = watch.Cleaner()
        t = "a\x1b[31mb\x1b]0;evil\x1b\\c\x1b]52;c;QQ==\x07d"
        assert "".join(c.feed(t[i:i + n]) for i in range(0, len(t), n)) + c.feed("", True) \
            == "a\x1b[31mbcd", n


def test_list_rows():
    out = '{"id": 7, "name": "a\\u001b[31mb\\nc"}\nnope\n[]\n{"id": "-x"}\n{"name": "no id"}\n'
    assert watch.parse("jobs", out) == [{"source": "jobs", "id": "7", "name": "ab c", "state": ""}]


def test_a_watch_window_is_known_by_its_command():
    argv = watch.argv("jobs", "7", ["my-jobs", "watch"])
    assert watch.of(argv) == ("jobs", "7")
    assert watch.of(["bash"]) is None and watch.of([]) is None


@pytest.fixture
def source(tmp_path):
    (tmp_path / "source.py").write_text(SOURCE, encoding="utf-8")
    cmd = [sys.executable, str(tmp_path / "source.py"), str(tmp_path / "log")]
    (tmp_path / "config.py").write_text(
        f"WIDGETS = []\nADVANCED = True\nWATCH = {{'jobs': {cmd!r}}}\n", encoding="utf-8")
    return tmp_path


def logged(source) -> str:
    p = source / "log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


@posix
def test_watch_a_run_read_only(source):
    sess = Session("watch")
    sess.env["PYS_CONFIG"] = str(source / "config.py")
    t = Term(PYS + ["attach"], sess.env, 90, 20)
    try:
        t.wait_for("$ ")
        row = t.text().splitlines()[-1]
        assert row.startswith(" pys  +  ▾  ◉  ?  ")          # ? stays the last button
        click(t, row.index("◉"), 19)
        t.wait_for("nightly tests")
        assert "watch: read only" in t.text() and "an option" not in t.text()
        t.send(b"\r")
        t.wait_for("SHOWING 7 plain")
        t.wait_for("read only: nothing you type")
        w = next(w for w in ls(sess)["windows"] if w["watching"])
        assert (w["watching"], w["name"], w["group"]) == ("jobs:7", "nightly tests", "jobs")
        wait(lambda: "tty" in logged(source), what=lambda: logged(source))
        assert "stdin ''" in logged(source) and "no tty" in logged(source)
        assert b"c3RvbGVu" not in bytes(t.raw) and b"evil title" not in bytes(t.raw)

        # keys, Ctrl-C, a paste, pys send: none arrives, and it says so
        t.send(b"hello\x03")
        t.wait_for("is read only")
        r = subprocess.run(PYS + ["send", "--enter", str(w["wid"]), "rm -rf"], env=sess.env,
                           capture_output=True, text=True, timeout=15, encoding="utf-8", errors="replace")
        assert r.returncode and "read only" in r.stderr
        assert "hello" not in t.text() and "rm -rf" not in t.text()

        # still so after a brain reload; opening it again goes to the same window
        sess.pys("reload")
        wait(lambda: sess.pys("ls", "--json", check=False).strip(), timeout=10)
        assert [x["watching"] for x in ls(sess)["windows"]] == [None, "jobs:7"]
        sess.pys("select", "0")
        t.send(b"\x1dW")
        t.wait_for("second one")
        t.send(b"\r")
        wait(lambda: ls(sess)["current"] == w["wid"], what=lambda: t.text())
        assert len(ls(sess)["windows"]) == 2

        # one that has ended: its text stays, with a line that says so
        t.send(b"\x1dW")
        t.wait_for("second one")
        click(t, 5, 2)                                    # its row
        t.wait_for("jobs: the end")
        assert "SHOWING 8 plain" in t.text()

        # closing it ends the viewer (no process left behind)
        sess.pys("select", str(w["wid"]))
        t.send(b"\x1dX")
        wait(lambda: len(ls(sess)["windows"]) == 2, what=lambda: t.text())
        pid = int(logged(source).split()[1])

        def gone():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            return False
        wait(gone, what=lambda: str(pid))
    finally:
        t.close()
        sess.kill()


@posix
def test_nothing_to_watch_and_a_broken_source(tmp_path):
    cfg = tmp_path / "config.py"
    sess = Session("watchnone")
    sess.env["PYS_CONFIG"] = str(cfg)
    t = Term(PYS + ["attach"], sess.env, 90, 20)
    try:
        t.wait_for("$ ")
        t.send(b"\x1dW")
        t.wait_for("nothing to watch")
        cfg.write_text("WATCH = {'jobs': ['/no/such/program']}\n", encoding="utf-8")
        sess.pys("reload")
        wait(lambda: sess.pys("ls", "--json", check=False).strip(), timeout=10)
        t.send(b"\x1dW")
        t.wait_for("jobs: /no/such/program: No such file")
        t.send(b"q")
        t.wait_until(lambda s: "watch: read only" not in s)
    finally:
        t.close()
        sess.kill()
