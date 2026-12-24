"""Hiding the group lines (prefix g, ⊟ / ⊞): one status row stays, with the window in front and
those you'd miss; kept across a reload; a phone's choice leaves a desktop's as it is."""

from __future__ import annotations

import json
import sys

import pytest

from harness import PYS, Session, Term
from py_screen import settings
from test_groups import ls, three_windows
from test_mouse import click, wait

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
PHONE = (45, 20)


def rows(sess: Session) -> list[int]:
    return [v["status_rows"] for v in ls(sess)["client_views"]]


def last(t: Term) -> str:
    return t.text().splitlines()[-1]


def many(sess: Session) -> list[int]:
    """Six windows in three groups, titles as long as agents' are."""
    a, b, c = three_windows(sess)
    for g in ("product-b", "product-c", "product-c"):
        sess.pys("new", "--group", g)
    wids = [w["wid"] for w in ls(sess)["windows"]]
    for w in wids:
        sess.pys("title", "--wid", str(w), f"product-comp-g{w} some work busy")
    return wids


def config(sess: Session, tmp_path, text: str) -> None:
    cfg = tmp_path / "config.py"
    cfg.write_text("WIDGETS = []\n" + text, encoding="utf-8")
    sess.env["PYS_CONFIG"] = str(cfg)


def test_the_button_on_a_phone(tmp_path):
    sess = Session("hidebtn")
    config(sess, tmp_path, "ADVANCED = True\n")
    t = Term(PYS + ["attach"], sess.env, *PHONE)
    try:
        t.wait_for("$ ")
        wids = many(sess)
        wait(lambda: rows(sess) == [7], what=lambda: t.text())
        assert last(t).startswith(" pys  +  ▾  ⊟  ?  ")
        click(t, last(t).index("⊟"), PHONE[1] - 1)
        wait(lambda: rows(sess) == [1], what=lambda: t.text())
        t.wait_until(lambda s: "⊞" in s and "product-a" not in s)
        assert ls(sess)["panes"][0]["h"] == PHONE[1] - 1     # the window has the rows
        assert f" {wids[0]}* " in last(t) and f" {wids[1]} " not in last(t)

        # a reload keeps them hidden, and the way back
        sess.pys("reload")
        wait(lambda: sess.pys("ls", "--json", check=False).strip(), timeout=10)
        wait(lambda: rows(sess) == [1], what=lambda: t.text())
        t.send(b"\x1d\x0c")
        t.wait_for("⊞")
        click(t, last(t).index("⊞"), PHONE[1] - 1)
        wait(lambda: rows(sess) == [7], what=lambda: t.text())
        t.wait_until(lambda s: "⊟" in s and "product-a" in s)
    finally:
        t.close()
        sess.kill()


def test_turning_advanced_off_brings_the_groups_back(tmp_path):
    """⊞ goes with ADVANCED, and a phone may have no prefix key: its groups must not stay hidden."""
    sess = Session("hideadv")
    config(sess, tmp_path, "ADVANCED = True\n")
    t = Term(PYS + ["attach"], sess.env, *PHONE)
    try:
        t.wait_for("$ ")
        many(sess)
        wait(lambda: rows(sess) == [7], what=lambda: t.text())
        click(t, last(t).index("⊟"), PHONE[1] - 1)
        wait(lambda: rows(sess) == [1], what=lambda: t.text())
        click(t, 2, PHONE[1] - 1)                           # " pys ": the settings
        t.wait_for(" py-screen settings")
        click(t, 4, settings.KEYS.index("ADVANCED") + 2)
        wait(lambda: rows(sess) == [7], what=lambda: t.text())
        t.send(b"q")
        t.wait_until(lambda s: "product-a" in s and s.splitlines()[-1].startswith(" pys  +  ▾  ?  ")
                     and "⊟" not in s and "⊞" not in s)
    finally:
        t.close()
        sess.kill()


def test_what_wants_you_stays_red_first_and_the_rest_is_counted(tmp_path):
    sess = Session("hidewant")
    config(sess, tmp_path, "")
    t = Term(PYS + ["attach"], sess.env, *PHONE)
    try:
        t.wait_for("$ ")
        wids = many(sess)
        wait(lambda: rows(sess) == [7], what=lambda: t.text())
        assert "⊟" not in t.text()                          # not ADVANCED: the key only
        t.send(b"\x1dg")
        wait(lambda: rows(sess) == [1], what=lambda: t.text())
        assert last(t).startswith(" pys  +  ▾  ?  ") and "⊞" not in last(t)
        for w in wids[1:5]:
            sess.pys("attn", "done", "--wid", str(w))
        sess.pys("attn", "ask", "--wid", str(wids[5]))
        t.wait_until(lambda s: f" {wids[5]}! " in s.splitlines()[-1])
        row = last(t)
        assert row.index(f" {wids[0]}* ") < row.index(f" {wids[5]}! ") < row.index(f" {wids[1]}! ")
        shown = sum(f" {w}! " in row for w in wids)
        assert shown == 5 or f" +{5 - shown} " in row, row   # none is lost without a word
        click(t, row.index(f" {wids[5]}! ") + 1, PHONE[1] - 1)   # a tap goes there
        wait(lambda: ls(sess)["current"] == wids[5], what=lambda: t.text())
    finally:
        t.close()
        sess.kill()


def test_the_count_opens_the_window_list(tmp_path):
    sess = Session("hidecount")
    config(sess, tmp_path, "")
    t = Term(PYS + ["attach"], sess.env, 32, 20)
    try:
        t.wait_for("$ ")
        wids = many(sess)
        t.send(b"\x1dg")
        wait(lambda: rows(sess) == [1], what=lambda: t.text())
        for w in wids[1:]:
            sess.pys("attn", "done", "--wid", str(w))
        t.wait_until(lambda s: " +" in s.splitlines()[-1][14:])
        click(t, last(t).rindex("+"), 19)
        t.wait_for(" Num  Title")
    finally:
        t.close()
        sess.kill()


def test_a_phone_and_a_desktop_each_keep_their_own(tmp_path):
    sess = Session("hidetwo")
    config(sess, tmp_path, "")
    desk = Term(PYS + ["attach"], sess.env, 100, 30)
    phone = None
    try:
        desk.wait_for("$ ")
        many(sess)
        wait(lambda: rows(sess)[0] > 1, what=lambda: desk.text())
        phone = Term(PYS + ["attach"], sess.env, *PHONE)
        wait(lambda: len(rows(sess)) == 2, what=lambda: desk.text())
        phone.send(b"\x1dg")

        def by_cols():
            return {v["cols"]: v["status_rows"] for v in ls(sess)["client_views"]}
        wait(lambda: by_cols()[45] == 1, what=lambda: phone.text())
        assert by_cols()[100] > 1
        phone.close()
        wait(lambda: len(rows(sess)) == 1, what=lambda: desk.text())
        phone = Term(PYS + ["attach"], sess.env, *PHONE)   # it comes back as it was
        wait(lambda: by_cols().get(45) == 1, what=lambda: phone.text())
        state = json.loads((sess.dir / "layout.json").read_text(encoding="utf-8"))
        assert state["hidden"] == {"small": True, "large": False}
    finally:
        if phone:
            phone.close()
        desk.close()
        sess.kill()


def test_nothing_to_hide_says_so():
    sess = Session("hidenone")
    t = Term(PYS + ["attach"], sess.env, 100, 20)
    try:
        t.wait_for("$ ")
        t.send(b"\x1dg")
        t.wait_for("no group lines to hide")
        assert rows(sess) == [1]
    finally:
        t.close()
        sess.kill()
