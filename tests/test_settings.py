"""The settings panel: prefix o or a click on " pys " opens it; a change applies at once and
is kept in config.d/50-settings.py, which the next brain reads like any drop-in."""

from __future__ import annotations

import json
import re
import sys

import pytest

from py_screen import settings


def test_the_file_reads_back_only_plain_values(tmp_path):
    p = tmp_path / "50-settings.py"
    settings.write({"STATUS_LINES": 3, "BUTTONS": False}, p)
    text = p.read_text(encoding="utf-8")
    assert text.index("BUTTONS = False") < text.index("STATUS_LINES = 3")   # panel order
    assert settings.read(p) == {"BUTTONS": False, "STATUS_LINES": 3}
    p.write_text(text + "MOUSE = 'no'\nSTATUS_LINES = 9\nimport os\nWIDGETS = []\n", encoding="utf-8")
    # not a value it offers: left out (the config loader still runs the file, so 9 counts
    # there; the panel's next write keeps only its own lines)
    assert settings.read(p) == {"BUTTONS": False, "STATUS_LINES": 3}
    assert settings.read(tmp_path / "none.py") == {}
    p.write_text("BUTTONS = (", encoding="utf-8")                           # broken: as if absent
    assert settings.read(p) == {}
    assert not list(tmp_path.glob(".*.tmp"))              # the atomic write left nothing


def test_the_about_line():
    from py_screen import about
    assert about.SLOGAN in about.line()
    import subprocess
    from pathlib import Path
    repo = Path(about.__file__).resolve().parents[2]
    if (repo / ".git").exists():                          # tests run from a checkout
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short=7", "HEAD"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
        assert sha in about.version() and "0.1.0" not in about.version()


def test_the_files_list(tmp_path, monkeypatch):
    """What "Files pys uses" lists, in order: the config, Claude Code's skills, pys's rule,
    its hooks, this pys's code and the Python that runs it."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("PYS_CONFIG", str(tmp_path / "cfg" / "config.py"))
    got = settings.files()
    kinds = [k for _, k, _, _ in got]
    assert kinds[0] == "config" and kinds[-2:] == ["program", "python"]
    assert kinds.index("skill") < kinds.index("rule") < kinds.index("hooks")
    assert ("✗", "missing: pys setup writes it") in [(s, w) for s, k, _, w in got if k == "rule"]
    from py_screen.agents import instructions
    instructions.rule_path().parent.mkdir(parents=True)
    instructions.rule_path().write_text(instructions.rule_text(), encoding="utf-8")
    assert [s for s, k, _, _ in settings.files() if k == "rule"] == ["✓"]


def test_skills_in_one_state_share_a_row(tmp_path, monkeypatch):
    """A third skill pushed the rule's row off a 20-row terminal (2026-12-16)."""
    from py_screen.agents import listing
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    names = sorted(p.parent.name for p in listing.SKILLS.glob("*/SKILL.md"))

    def skills():
        return [(s, where, what) for s, k, where, what in settings.files() if k == "skill"]
    (state, where, what), = skills()                      # none linked: one row names them all
    assert state == "✗" and all(n in where for n in names) and len(names) >= 3
    own = tmp_path / "claude" / "skills" / names[0]        # the user's own: a row of its own
    own.mkdir(parents=True)
    rows = skills()
    assert len(rows) == 2 and rows[0][0] == "⚠" and rows[0][1].endswith(names[0])
    assert names[0] not in rows[1][1]


def test_step():
    assert settings.step("BUTTONS", True) is False
    assert settings.step("STATUS_LINES", 2) == 3 and settings.step("STATUS_LINES", 5) == 1
    assert settings.step("STATUS_LINES", 7) == 1          # a config's own value: back to the first


def test_nudge():
    assert settings.nudge("STATUS_LINES", 2, 1) == 3 and settings.nudge("STATUS_LINES", 2, -1) == 1
    assert settings.nudge("STATUS_LINES", 5, 1) == 5 and settings.nudge("STATUS_LINES", 1, -1) == 1
    assert settings.nudge("STATUS_LINES", 8, 1) == 8      # a config's own 8: + leaves it
    assert settings.nudge("STATUS_LINES", 8, -1) == 5     # − brings it into the panel's range
    assert settings.nudge("BUTTONS", True, 1) is False and settings.nudge("MOUSE", False, -1) is True
    assert settings.numeric("STATUS_LINES") and not settings.numeric("BUTTONS")


@pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
def test_the_panel_changes_and_keeps_a_setting(tmp_path):
    from harness import PYS, Session, Term
    from test_mouse import click, wait
    cfg = tmp_path / "config.py"
    cfg.write_text("STATUS_LINES = 2\n", encoding="utf-8")
    sess = Session("settings")
    sess.env["PYS_CONFIG"] = str(cfg)
    t = Term(PYS + ["attach"], sess.env, 100, 20)
    kept = tmp_path / "config.d" / settings.FILE
    try:
        t.wait_for("$ ")
        assert t.text().splitlines()[-1].startswith(" pys  +  ▾  ?  ")
        t.send(b"\x1do")                                  # prefix o
        t.wait_for(" py-screen settings")
        assert "from config.py" in t.text()               # STATUS_LINES' row says where
        rows = t.text().splitlines()[2:2 + len(settings.ROWS)]
        ends = {max(r.find("   default"), r.find("   from "), r.find("   set here")) for r in rows}
        assert len(ends) == 1, rows                       # every value ends in one column
        assert " Files pys uses" in t.text() and "✓ config" in t.text()
        assert re.search(r"(dev|\d{8}\.\d+) · [0-9a-f]{7}", t.text().splitlines()[0])  # version
        assert " rule " in t.text()                     # the panel is cut at 20 rows; the
        # whole list is test_the_files_list's
        t.send(b"\r")                                     # row 1: the buttons, off
        wait(lambda: kept.exists() and "BUTTONS = False" in kept.read_text(encoding="utf-8"),
             what=lambda: t.text())
        wait(lambda: "set here" in t.text(), what=lambda: t.text())
        t.send(b"q")
        wait(lambda: t.text().splitlines()[-1].startswith(" pys  0* sh"), what=lambda: t.text())

        click(t, 2, 19)                                   # a click on " pys " opens it too
        t.wait_for(" py-screen settings")
        y = settings.KEYS.index("STATUS_LINES") + 2
        click(t, 10, y)                                   # a click on the row: 2 -> 3
        wait(lambda: "STATUS_LINES = 3" in kept.read_text(encoding="utf-8"), what=lambda: kept.read_text(encoding="utf-8"))
        # the file is written before the panel redraws: wait for the screen too
        wait(lambda: "− 3 +" in t.text().splitlines()[y], what=lambda: t.text())
        click(t, t.text().splitlines()[y].rindex("+"), y)   # +: one up
        wait(lambda: "STATUS_LINES = 4" in kept.read_text(encoding="utf-8"), what=lambda: kept.read_text(encoding="utf-8"))
        wait(lambda: "− 4 +" in t.text().splitlines()[y], what=lambda: t.text())
        click(t, t.text().splitlines()[y].index("−"), y)  # −: one down
        wait(lambda: "STATUS_LINES = 3" in kept.read_text(encoding="utf-8"), what=lambda: kept.read_text(encoding="utf-8"))
        t.send(b"5")                                      # a digit sets it
        wait(lambda: "STATUS_LINES = 5" in kept.read_text(encoding="utf-8"), what=lambda: kept.read_text(encoding="utf-8"))
        t.send(b"+")                                      # the top: stays, and says so
        wait(lambda: "the most here; more in config.py" in t.text(), what=lambda: t.text())
        t.send(b"\x1b[D")                                 # ←: one down
        wait(lambda: "STATUS_LINES = 4" in kept.read_text(encoding="utf-8"), what=lambda: kept.read_text(encoding="utf-8"))
        t.send(b"3")
        wait(lambda: "STATUS_LINES = 3" in kept.read_text(encoding="utf-8"), what=lambda: kept.read_text(encoding="utf-8"))
        click(t, 10, 15)                                  # off the rows: closes
        wait(lambda: " py-screen settings" not in t.text(), what=lambda: t.text())

        old = sess.pys("ls", "--json")
        sess.pys("reload")                                # a new brain reads the file
        wait(lambda: sess.pys("ls", "--json", check=False).strip(), timeout=10)
        t.send(b"\x1d\x0c")                               # prefix C-l: its own frame
        wait(lambda: t.text().splitlines()[-1].startswith(" pys  0* sh"), what=lambda: t.text())
        assert json.loads(old)["windows"] == json.loads(sess.pys("ls", "--json"))["windows"]
    finally:
        t.close()
        sess.kill()


@pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
@pytest.mark.parametrize("on", [True, False])
def test_the_motto_in_the_blank(tmp_path, on):
    """The motto sits in the status line's blank space when it fits; SLOGAN = False, none.
    The tabs take the room first: a narrow terminal shows no motto."""
    from harness import PYS, Session, Term
    from py_screen.about import MOTTO
    cfg = tmp_path / "config.py"
    cfg.write_text(f"SLOGAN = {on}\n", encoding="utf-8")
    for cols, want in ((100, on), (40, False)):
        sess = Session("motto")
        sess.env["PYS_CONFIG"] = str(cfg)
        t = Term(PYS + ["attach"], sess.env, cols, 12)
        try:
            t.wait_for("$ ")
            t.wait_for(" 0* sh")
            assert (MOTTO in t.text().splitlines()[-1]) is want, (cols, t.text().splitlines()[-1])
        finally:
            t.close()
            sess.kill()
