"""Voice messages (OSC 729): out of a window's bytes before the engine, on to one terminal only
from a window that is allowed, and the terminal's answer to the window that asked, never to
another and never as text into an agent."""
from __future__ import annotations

import base64
import json
import os
import random
import re
import sys
import time

import pytest

from harness import PYS, Session, Term
from py_screen import term, voice
from test_mouse import wait


def msg(marks: str, text: str | None = "Hello", end: bytes = b"\x1b\\") -> bytes:
    body = b"" if text is None else b";" + base64.b64encode(text.encode("utf-8"))
    return b"\x1b]729;" + marks.encode("ascii") + body + end


def run(chunks) -> tuple[bytes, list[bytes]]:
    f = voice.Filter()
    rest, found = b"", []
    for c in chunks:
        r, p = f.feed(c)
        rest, found = rest + r, found + p
    return rest + f.flush(), found


# ---- the filter ------------------------------------------------------------------
def test_messages_come_out_of_the_middle_of_anything_cut_anywhere():
    rng = random.Random(729)
    app = ("\x1b[1;31mred\x1b[0m 你好 \x1b]2;title\x07\x1b[?2026h\x1b]8;;http://x\x1b\\k\x1b]8;;\x1b\\"
           "\x1bP+q\x1b\\ \x1b]72;x\x07 end\r\n").encode("utf-8")
    for _ in range(3000):
        sent = [msg(f"l=en:i=m{n}", "x" * rng.randrange(200), rng.choice([b"\x07", b"\x1b\\"]))
                for n in range(rng.randrange(1, 4))]
        cuts = sorted(rng.randrange(len(app) + 1) for _ in sent)
        data, at = b"", 0
        for c, m in zip(cuts, sent):
            data, at = data + app[at:c] + m, c
        data += app[at:]
        ends = sorted(rng.randrange(len(data)) for _ in range(rng.randrange(6)))
        assert run(data[a:b] for a, b in zip([0, *ends], [*ends, len(data)])) == (app, sent)
    data = app[:9] + msg("l=en") + app[9:]
    assert run(data[i:i + 1] for i in range(len(data))) == (app, [msg("l=en")])


def test_a_long_one_is_dropped_and_one_without_an_end_hides_no_more_than_its_line():
    fits = b"\x1b]729;l=en;" + b"A" * (640 - 13) + b"\x1b\\"
    long = b"\x1b]729;l=en;" + b"A" * (640 - 12) + b"\x1b\\"
    assert (len(fits), len(long)) == (640, 641)
    for size in (1, 7, 100, 5000):
        cut = lambda d: (d[i:i + size] for i in range(0, len(d), size))
        assert run(cut(b"a" + fits + b"b")) == (b"ab", [fits])
        assert run(cut(b"a" + long + b"b" + fits)) == (b"ab", [fits])
        assert run(cut(b"a" + long * 9 + b"b")) == (b"ab", [])
        assert run(cut(b"a\x1b]729;l=en;QUJD\r\nnext")) == (b"a\r\nnext", [])
        assert run(cut(b"a\x1b]729;l=en;" + b"Q" * 900 + b"\x1b[1mnext")) == (b"a\x1b[1mnext", [])
        assert run(cut(b"\x1b]729;l=e" + fits)) == (b"", [fits])
    assert run([b"\x1b"]) == (b"\x1b", []) and run([b"a\x1b]72"]) == (b"a\x1b]72", [])


@pytest.mark.parametrize("engine", sorted(term.ENGINES))
def test_the_screen_is_the_same_as_without_them(engine):
    from py_screen.brain import Window
    app = "\x1b[2;3H\x1b[1;32mgreen\x1b[0m 你好\x1b]2;the title\x07\x1b[4;1Hlast".encode("utf-8")
    plain = term.ENGINES[engine](40, 6, 0)
    plain.feed(app)
    for at in range(len(app) + 1):
        w = Window(0, 0, ["sh"], term.ENGINES[engine](40, 6, 0))
        w.pending += app[:at] + msg("l=en:i=a") + app[at:]
        w.parse(len(w.pending))
        assert [w.term.row(y, 40) for y in range(6)] == [plain.row(y, 40) for y in range(6)], at
        assert w.term.title == "the title" and w.voice_new == [msg("l=en:i=a")]


def test_what_the_keeper_replays_is_not_said_again():
    from py_screen.brain import Window
    w = Window(0, 0, ["sh"], term.new(40, 6, 0))
    old, new = msg("l=en:i=old:r=1"), msg("l=en:i=new:r=1")
    w.pending += b"a" + old + b"b"
    w.noack = len(w.pending)                                # a reload: these came before
    w.pending += b"c" + new
    assert w.parse(len(w.pending)) == len(b"c" + new)
    assert w.voice_new == [new] and w.term.display[0].rstrip() == "abc"


def test_what_is_a_message():
    assert voice.marks(msg("l=en:i=a1:new=x-1")) == {"l": "en", "i": "a1", "new": "x-1", "text": "ok"}
    assert voice.marks(msg("a=?:i=q", None))["a"] == "?"
    assert voice.marks(b"\x1b]729;l=en;not base64!\x07")["text"] == "bad"
    for bad in (b"\x1b]729;\x07", b"\x1b]729;L=en;\x07", b"\x1b]729;l=en:i=a:i=b;\x07",
                b"\x1b]729;l=e n;\x07", b"\x1b]729;l=\xe4;\x07"):
        assert voice.marks(bad) is None, bad


def test_an_agent_is_known_by_its_program(monkeypatch):
    from py_screen.agents import procs
    table = {1: ("bash", ["-bash"]), 2: ("node", ["node", "/usr/lib/claude"]),
             3: ("vim", ["vim", "claude.md"]), 4: ("codex", ["/opt/codex"])}
    monkeypatch.setattr(procs, "comm", lambda p: table[p][0])
    monkeypatch.setattr(procs, "cmdline", lambda p: table[p][1])
    monkeypatch.setattr("py_screen.agents.claude.session_of", lambda p: None)
    for kids, agent in (([], False), ([3], False), ([2], True), ([3, 4], True)):
        monkeypatch.setattr(procs, "children_map", lambda: {1: kids})
        assert voice.agent_in(1) is agent, kids

    def broken():
        raise OSError
    monkeypatch.setattr(procs, "children_map", broken)
    assert voice.agent_in(1) is True                        # can't tell: nothing is typed


# ---- through a real server -------------------------------------------------------
posix = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
OUT = re.compile(rb"\x1b\]729;[^\x07\x1b]*(?:\x07|\x1b\\)")
# A program that writes argv[1] to its terminal and keeps, in argv[2], all that is typed at it.
ASKER = r"""
import os, select, sys, time, tty
tty.setraw(0)
os.write(1, sys.argv[1].encode().decode("unicode_escape").encode("latin-1"))
with open(sys.argv[2], "wb", buffering=0) as f:
    end = time.time() + float(sys.argv[3])
    while time.time() < end:
        if select.select([0], [], [], 0.1)[0]:
            f.write(os.read(0, 4096))
"""


def out(t: Term, since: int = 0) -> list[bytes]:
    with t.lock:
        return OUT.findall(bytes(t.raw[since:]))


def info(sess: Session, wid: int) -> dict:
    return next(w for w in json.loads(sess.pys("ls", "--json"))["windows"] if w["wid"] == wid)["voice"]


@pytest.fixture
def pair(tmp_path):
    """A server with a client attached, its window 0 in front; ask() opens a window in the back
    whose program sends a message; got() is what was typed at it."""
    sess = Session("voice")
    t = Term(PYS + ["attach"], sess.env, 120, 30)
    (tmp_path / "asker.py").write_text(ASKER, encoding="utf-8")

    class Pair:
        n = 0

        def ask(self, message: bytes, allow: bool = True, name: str = sys.executable, secs=30):
            Pair.n += 1
            log, go = tmp_path / f"got{Pair.n}", tmp_path / f"go{Pair.n}"
            wid = json.loads(sess.pys("new", "sh", "-c", f'while [ ! -e {go} ]; do sleep 0.05; done; '
                             f'"$@"; exec sleep 60', "sh", name, str(tmp_path / "asker.py"),
                             message.decode("latin-1").encode("unicode_escape").decode("ascii"),
                             str(log), str(secs)))["wid"]
            sess.pys("select", "0")
            if allow:
                sess.pys("voice", "allow", "--wid", str(wid))
            go.touch()
            return wid, (lambda: log.read_bytes() if log.exists() else b"")
    p = Pair()
    p.sess, p.t, p.tmp = sess, t, tmp_path
    try:
        t.wait_for("$ ")
        yield p
    finally:
        t.close()
        sess.kill()


@posix
def test_off_until_allowed_and_the_sender_hears_it(pair):
    m = msg("l=en:i=a1:r=1")
    wid, got = pair.ask(m, allow=False)
    wait(lambda: got() == voice.answer("a1", "off"), what=got)
    assert out(pair.t) == []
    v = info(pair.sess, wid)
    assert v["allowed"] is False and (v["ask"]["state"], v["ask"]["from"]) == ("off", "pys")
    assert pair.sess.pys("voice", "--wid", str(wid)) == "not allowed\n"


@posix
def test_from_a_window_in_the_back_and_the_answer_to_it_alone(pair):
    m = msg("l=zh:i=a1:r=1", "你好", b"\x07")
    other, other_got = pair.ask(b"ready", secs=30)
    wid, got = pair.ask(m)
    wait(lambda: out(pair.t) == [m], what=lambda: out(pair.t))         # as it was, once
    v = info(pair.sess, wid)
    assert v["allowed"] and v["ask"]["id"] == "a1" and v["ask"]["state"] is None
    pair.t.send(b"ab" + voice.answer("a1", "ok") + b"cd")
    wait(lambda: got() == voice.answer("a1", "ok"), what=got)
    pair.t.wait_for("$ abcd")                               # the keys around it: in front
    time.sleep(0.3)
    assert other_got() == b"" and "729" not in pair.t.text()
    assert (v := info(pair.sess, wid)["ask"])["state"] == "ok" and v["from"] == "terminal"
    assert info(pair.sess, other)["ask"] is None


@posix
def test_answers_nobody_asked_for_reach_no_window(pair):
    front, front_got = pair.ask(msg("l=en:i=quiet"))        # no r=1: no answer is due
    wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
    pair.sess.pys("select", str(front))
    time.sleep(0.3)
    for a in (voice.answer("quiet", "ok"), voice.answer("other", "ok"), msg("l=en:i=x:r=1"),
              b"\x1b]729;a=r:i=quiet:s=rm\x1b\\", b"\x1b]729;" + b"A" * 900 + b"\x07"):
        pair.t.send(a)
        pair.t.send(b".")
        time.sleep(0.1)
    wait(lambda: front_got().count(b".") == 5, what=front_got)
    assert front_got() == b"....."


@posix
def test_an_answer_cut_in_two_and_the_escape_key(pair):
    wid, got = pair.ask(msg("l=en:i=a1:r=1"))
    wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
    pair.sess.pys("select", str(wid))
    a = voice.answer("a1", "mute")
    for part in (a[:1], a[1:9], a[9:]):
        pair.t.send(part)
        time.sleep(0.005)
    wait(lambda: got() == a, what=got)
    pair.t.send(b"\x1b")                                    # Escape alone still arrives
    wait(lambda: got() == a + b"\x1b", what=got)
    pair.t.send(b"\x1b]729;a=r:i=a1")                       # one that never ends
    time.sleep(voice.UNFINISHED + 0.5)
    pair.t.send(b"xyz")
    wait(lambda: got() == a + b"\x1bxyz", what=got)


@posix
def test_never_typed_into_an_agent_but_kept_for_ls(pair):
    agent = pair.tmp / "claude"
    agent.symlink_to(os.path.realpath(sys.executable))
    wid, got = pair.ask(msg("a=?:i=q1:r=1", None), name=str(agent))
    wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
    pair.t.send(voice.answer("q1", "ok"))
    wait(lambda: info(pair.sess, wid)["ask"]["state"] == "ok", what=lambda: info(pair.sess, wid))
    denied, denied_got = pair.ask(msg("l=en:i=q2:r=1"), allow=False, name=str(agent))
    wait(lambda: info(pair.sess, denied)["ask"], what=lambda: info(pair.sess, denied))
    time.sleep(0.7)
    assert got() == b"" and denied_got() == b""


@posix
def test_a_question_without_r_is_only_kept_and_a_late_answer_dropped(pair):
    wid, got = pair.ask(msg("a=?:i=q", None))
    wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
    pair.t.send(voice.answer("q", "ok"))
    wait(lambda: info(pair.sess, wid)["ask"]["state"] == "ok", what=lambda: info(pair.sess, wid))
    late, late_got = pair.ask(msg("l=en:i=late:r=1"))
    wait(lambda: len(out(pair.t)) == 2, what=lambda: out(pair.t))
    time.sleep(voice.ANSWER_WAIT + 0.3)
    pair.t.send(voice.answer("late", "ok"))
    time.sleep(0.5)
    assert got() == b"" and late_got() == b""
    assert info(pair.sess, late)["ask"]["state"] is None


@posix
def test_two_windows_with_one_id_the_second_is_refused(pair):
    a, a_got = pair.ask(msg("l=en:i=same:r=1"))
    wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
    # within ANSWER_WAIT of the first: window 0's own shell asks with the same id
    pair.sess.pys("voice", "allow", "--wid", "0")
    pair.t.send("printf '\\033]729;l=en:i=same:a=?;\\007'\r")
    wait(lambda: info(pair.sess, 0)["ask"], what=lambda: info(pair.sess, 0))
    assert info(pair.sess, 0)["ask"]["state"] == "bad" and len(out(pair.t)) == 1
    pair.t.send(voice.answer("same", "ok"))
    wait(lambda: a_got() == voice.answer("same", "ok"), what=a_got)


@posix
def test_one_terminal_the_last_typed_in_and_none_attached(pair):
    second = Term(PYS + ["attach"], pair.sess.env, 100, 30)
    try:
        second.wait_for("$ ")
        time.sleep(0.3)
        pair.t.send(b"x")                                   # the first one, typed in last
        pair.t.wait_for("$ x")
        pair.ask(msg("l=en:i=one"))
        wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
        second.send(b"y")
        second.wait_for("$ xy")
        wid, got = pair.ask(msg("l=en:i=two:r=1"))
        wait(lambda: len(out(second)) == 1, what=lambda: out(second))
        pair.t.send(voice.answer("two", "ok"))              # not the terminal that was asked
        time.sleep(0.4)
        assert got() == b"" and len(out(pair.t)) == 1
        second.send(voice.answer("two", "ok"))
        wait(lambda: got() == voice.answer("two", "ok"), what=got)
    finally:
        second.close()
    pair.t.send(b"\x1dd")                                   # detach the last one
    pair.t.wait_exit()
    wid, got = pair.ask(msg("l=en:i=three:r=1"))
    wait(lambda: got() == voice.answer("three", "off"), what=got)


@posix
def test_a_reload_keeps_the_permission_and_repeats_nothing(pair):
    wid, _ = pair.ask(msg("l=en:i=a1"))
    wait(lambda: len(out(pair.t)) == 1, what=lambda: out(pair.t))
    pid = json.loads(pair.sess.pys("ls", "--json"))["pid"]
    pair.sess.pys("reload")
    wait(lambda: json.loads(pair.sess.pys("ls", "--json", check=False) or '{"pid": 0}')["pid"]
         not in (0, pid), what=lambda: "no new brain")
    time.sleep(0.7)
    assert pair.sess.pys("voice", "--wid", str(wid)) == "allowed\n" and len(out(pair.t)) == 1
    pair.sess.pys("voice", "deny", "--wid", str(wid))
    assert info(pair.sess, wid)["allowed"] is False


@posix
def test_voice_true_allows_every_window_not_denied(tmp_path, monkeypatch):
    from py_screen import config
    cfg = tmp_path / "config.py"
    monkeypatch.setenv("PYS_CONFIG", str(cfg))
    for text, on in (("", False), ("VOICE = 1\n", False), ("VOICE = True\n", True)):
        cfg.write_text(text, encoding="utf-8")
        assert config.load_config().voice is on, text
    sess = Session("voiceon")
    sess.env["PYS_CONFIG"] = str(cfg)
    t = Term(PYS + ["attach"], sess.env, 100, 30)
    say = "printf '\\033]729;l=en:i=%s;\\007'\r"
    try:
        t.wait_for("$ ")
        for _ in range(2):
            sess.pys("new", "sh")
        sess.pys("voice", "deny", "--wid", "2")
        assert [sess.pys("voice", "--wid", w) for w in "12"] == ["allowed\n", "not allowed\n"]
        sess.pys("send", "2", say % "no")
        sess.pys("send", "1", say % "yes")
        wait(lambda: out(t) == [b"\x1b]729;l=en:i=yes;\x07"], what=lambda: out(t))
        pid = json.loads(sess.pys("ls", "--json"))["pid"]
        sess.pys("reload")
        wait(lambda: json.loads(sess.pys("ls", "--json", check=False) or '{"pid": 0}')["pid"]
             not in (0, pid), what=lambda: "no new brain")
        assert [info(sess, w)["allowed"] for w in (1, 2)] == [True, False]
        assert len(out(t)) == 1
    finally:
        t.close()
        sess.kill()


@posix
def test_a_long_message_in_pieces_and_a_flood(pair):
    pieces = [msg("l=en:i=p:r=1:m=1", "one "), msg("l=en:i=p:r=1", "two")]
    wid, got = pair.ask(b"".join(pieces))
    wait(lambda: out(pair.t) == pieces, what=lambda: out(pair.t))
    pair.t.send(voice.answer("p", "ok"))
    wait(lambda: got() == voice.answer("p", "ok"), what=got)
    denied, denied_got = pair.ask(b"".join(pieces), allow=False)
    wait(lambda: denied_got() == voice.answer("p", "off"), what=denied_got)   # once, not twice
    start = len(pair.t.raw)
    pair.ask(b"".join(msg(f"l=en:i=f{n}") for n in range(400)))
    time.sleep(1.5)
    assert 0 < len(out(pair.t, start)) <= 3 * voice.RATE
