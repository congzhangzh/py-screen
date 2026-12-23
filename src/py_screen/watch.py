"""Watching what another program runs (WATCH in the config, prefix W, the ◉ button): read only.

A source is a program that runs things of its own out of sight (agents without a terminal,
jobs) and can say what it runs. pys knows two commands of it, nothing else:

    <command> list        one JSON object per line: {"id": …, "name": …, "state": …}
    <command> show <id>   what that one has written, then what it writes, until it ends;
                          plain text, colours allowed

`show` runs in a pys window under this module, which is what makes the window read only, not
a promise of the source: the command has no way to hear you. Its stdin is /dev/null and it is
in a session of its own, so it has no terminal to read from either; what it writes comes
through a pipe, and only text and colours go on to the window (no clipboard, no title, no
notification, no question a terminal would answer). The brain also drops every key, click and
paste for such a window. Closing it ends `show`, the viewer, never the program it shows:
pys knows no command that would."""

from __future__ import annotations

import asyncio
import codecs
import json
import os
import re
import signal
import subprocess
import sys

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")       # never an option (no leading -)
SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,15}")     # also its windows' group
LIST_TIMEOUT = 5.0
LIST_MAX = 200                    # rows of one source
MARK = "_watch"                   # the hidden subcommand: pys _watch <source> <id> <command…>
# What may pass from the program to the window: printable text, newline, tab, and SGR.
ESCAPES = re.compile(r"\x1b\[([0-9;:]*)m"            # 1: a colour, kept
                     r"|\x1b\[[0-?]*[ -/]*[@-~]"     # any other CSI
                     r"|\x1b[\]PX^_].{0,4096}?(?:\x07|\x1b\\)"   # OSC, DCS, SOS, PM, APC with their text
                     r"|\x1b(?:[ -/]+[0-~]|[0-OQ-WYZ\\`-~])", re.S)      # a short escape
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1a\x1c-\x1f\x7f-\x9f]")
HOLD_MAX = 4096                   # an escape longer than this is no escape: dropped


def clean(text: str) -> str:
    """text with only printable characters, newlines, tabs and colours."""
    out, at = [], 0
    for m in ESCAPES.finditer(text):
        out.append(text[at:m.start()].replace("\x1b", ""))
        if m.group(1) is not None:
            out.append(m.group(0))
        at = m.end()
    out.append(text[at:].replace("\x1b", ""))
    return CONTROL.sub("", "".join(out))


class Cleaner:
    """clean() for text that comes in pieces: an escape cut at a piece's end waits for its rest."""

    def __init__(self) -> None:
        self.held = ""

    def feed(self, text: str, last: bool = False) -> str:
        text = self.held + text
        self.held = ""
        if not last:
            done = 0
            for m in ESCAPES.finditer(text):
                done = m.end()
            i = text.find("\x1b", done)           # one that hasn't ended yet
            if i >= 0 and len(text) - i <= HOLD_MAX:
                text, self.held = text[:i], text[i:]
        return clean(text)


def one_line(v: object, n: int) -> str:
    """v as one plain line of at most n characters: no colours either."""
    return " ".join(re.sub(r"\x1b\[[0-9;:]*m", "", clean(str(v))).split())[:n]


def parse(source: str, out: str) -> list[dict]:
    """The rows of a source's `list`; a line that is no such object is skipped, so a source
    may be newer than pys."""
    rows = []
    for line in out.splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if not isinstance(x, dict) or not ID.fullmatch(str(x.get("id", ""))):
            continue
        rows.append({"source": source, "id": str(x["id"]),
                     "name": one_line(x.get("name") or x["id"], 80),
                     "state": one_line(x.get("state") or "", 16)})
    return rows[:LIST_MAX]


async def listing(source: str, cmd: list[str]) -> tuple[list[dict], str]:
    """(rows, error) of one source."""
    try:
        p = await asyncio.create_subprocess_exec(
            *cmd, "list", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    except OSError as e:
        return [], f"{source}: {cmd[0]}: {e.strerror or e}"
    try:
        out, _ = await asyncio.wait_for(p.communicate(), LIST_TIMEOUT)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        return [], f"{source}: no answer in {LIST_TIMEOUT:.0f} s"
    if p.returncode:
        return [], f"{source}: its list ended with {p.returncode}"
    return parse(source, out.decode("utf-8", "replace")), ""


def argv(source: str, id: str, cmd: list[str]) -> list[str]:
    """The command of the window that shows it."""
    return [sys.executable, "-m", "py_screen", MARK, source, id, *cmd]


def of(cmd: list[str]) -> tuple[str, str] | None:
    """(source, id) of a watch window, read from its own command: so a brain that starts
    again, even without its saved state, knows it for read only."""
    return (cmd[4], cmd[5]) if cmd[1:4] == ["-m", "py_screen", MARK] and len(cmd) > 6 else None


def main(args: list[str]) -> int:
    """pys _watch <source> <id> <command…>: run `<command> show <id>`, pass on its text."""
    source, id, *cmd = args
    if not cmd or not ID.fullmatch(id):
        sys.exit("pys: _watch is pys's own")
    try:
        p = subprocess.Popen([*cmd, "show", id], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             start_new_session=os.name == "posix")
    except OSError as e:
        print(f"{source}: {cmd[0]}: {e.strerror or e}", flush=True)
        p = None

    def close(*_: object) -> None:                # the window closes: the viewer goes too
        if p and p.poll() is None:
            p.terminate()
        os._exit(0)
    for name in ("SIGHUP", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), close)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if p:
        assert p.stdout is not None
        dec, cl = codecs.getincrementaldecoder("utf-8")("replace"), Cleaner()
        while data := os.read(p.stdout.fileno(), 65536):
            sys.stdout.write(cl.feed(dec.decode(data)))
            sys.stdout.flush()
        sys.stdout.write(cl.feed(dec.decode(b"", True), True))
        code = p.wait()
        print(f"\x1b[0;90m── {source}: the end" + (f" (its viewer ended with {code})" if code else "")
              + " · prefix X closes this window ──\x1b[0m", flush=True)
    import threading
    threading.Event().wait()                      # what it showed stays until you close it
    return 0
