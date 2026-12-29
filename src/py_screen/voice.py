"""Voice messages: a program asks the terminal at your end to speak a sentence.

    ESC ] 729 ; <key=value, joined by ":"> ; <base64 text> ESC \\

pys speaks nothing. It takes every such message out of a window's bytes before the screen
engine reads them, in every window: an agent's shell writes to the agent's own terminal, so a
message can land in the middle of the agent's sequences, and what is left must be whole again.
What the brain does with one is in brain.py ("voice messages"): it goes on to your terminal
only from a window you allowed (`pys voice allow`, or VOICE = True for all). The terminal's answer (a=r) comes in as if
typed; the same Filter takes it out of every client's input, so it never reaches a window as
keys, and the window that asked gets one put together again from two checked words.
"""

from __future__ import annotations

import re

START = b"\x1b]729;"
PIECE_MAX = 640              # one message or piece of one, whole; a longer one is dropped
ID_MAX = 32
OPEN_MAX = 8                 # messages in pieces under way, per window
RATE = 32                    # pieces a second, per window; what is over it is dropped
ANSWER_WAIT = 2.0            # s: who asks stops listening then; a later answer would be typing
ESC_HOLD = 0.03              # s: an ESC that ends a read, when an answer may have been cut there
EXPECT = 30.0                # s after the last message to a terminal: when that is
UNFINISHED = 1.0             # s: an answer that never ends stops taking keys
STATES = ("ok", "off", "mute", "lang", "full", "bad")

_CONTROL = re.compile(rb"[\x00-\x1f\x7f]")
_VALUE = rb"[a-z]+=[A-Za-z0-9_.?-]+"
_PIECE = re.compile(rb"\x1b\]729;(" + _VALUE + rb"(?::" + _VALUE + rb")*)(?:;([^\x00-\x1f\x7f]*))?"
                    rb"(?:\x07|\x1b\\)")
_BASE64 = re.compile(rb"[A-Za-z0-9+/]*={0,2}")


class Filter:
    """Splits a byte stream, cut anywhere, into the rest and the messages in it."""

    def __init__(self) -> None:
        self.held = b""          # the start of a message, or of what may be one
        self.skipping = False    # inside one that is too long, up to its end

    def feed(self, data: bytes) -> tuple[bytes, list[bytes]]:
        """(everything else, [whole message, ...]). A message ends with BEL or ESC \\; any
        other control character cuts it off (it is dropped, the character counts), so one that
        never ends hides no more than a line."""
        if not self.held and not self.skipping and START not in data \
                and data.rfind(b"\x1b", -len(START) + 1) < 0:
            return data, []
        data, self.held = self.held + data, b""
        rest: list[bytes] = []
        found: list[bytes] = []
        i = 0
        while True:
            if self.skipping:
                body = i
            else:
                at = data.find(START, i)
                if at < 0:
                    cut = data.rfind(b"\x1b", max(i, len(data) - len(START) + 1))
                    if cut < 0 or not START.startswith(data[cut:]):
                        cut = len(data)
                    rest.append(data[i:cut])
                    self.held = data[cut:]
                    break
                rest.append(data[i:at])
                i, body = at, at + len(START)
            m = _CONTROL.search(data, body)
            stop = m.start() if m else len(data)
            if m is None or data[stop:] == b"\x1b":          # its end is still to come
                if self.skipping or stop - i > PIECE_MAX:
                    self.skipping, self.held = True, data[stop:]
                else:
                    self.held = data[i:]
                break
            end = (stop + 1 if data[stop] == 7 else
                   stop + 2 if data[stop:stop + 2] == b"\x1b\\" else 0)
            if end and not self.skipping and end - i <= PIECE_MAX:
                found.append(data[i:end])
            self.skipping = False
            i = end or stop
        return b"".join(rest), found

    @property
    def inside(self) -> bool:
        """In a message that has begun (not only an ESC that may begin one)."""
        return self.skipping or self.held.startswith(START)

    def flush(self) -> bytes:
        """Nothing more came: an ESC or the like was just that; an unfinished message goes."""
        out = b"" if self.inside else self.held
        self.held, self.skipping = b"", False
        return out


def marks(piece: bytes) -> dict[str, str] | None:
    """A message's marks; None if it is malformed (one key twice included, which two readers
    could take differently). "text" is "bad" in it when its text is no base64."""
    m = _PIECE.fullmatch(piece)
    if m is None:
        return None
    pairs = [x.split("=", 1) for x in m[1].decode("ascii").split(":")]
    d = dict(pairs)
    if len(d) != len(pairs):
        return None
    d["text"] = "ok" if _BASE64.fullmatch(m[2] or b"") else "bad"
    return d


def ident(m: dict[str, str]) -> str:
    return m.get("i", "-")[:ID_MAX]


def answer(i: str, state: str) -> bytes:
    return f"\x1b]729;a=r:i={i}:s={state}\x1b\\".encode("ascii")


# Coding agents by their program's name, beside Claude Code's own session files.
AGENTS = ("claude", "codex", "gemini", "opencode", "aider", "goose", "amp", "cursor-agent")


def agent_in(pid: int) -> bool:
    """An AI agent runs in the window whose first process is pid. An answer written there
    would be text in its input line, so when this can't be told it says yes."""
    try:
        from .agents import claude, procs
        for p in (pid, *procs.descendants(pid, procs.children_map())):
            if claude.session_of(p) is not None:
                return True
            argv = [a.replace("\\", "/").rsplit("/", 1)[-1].lower() for a in procs.cmdline(p)[:2]]
            names = [procs.comm(p).lower(), *argv[:1]]
            if argv and argv[0].startswith(("node", "bun", "python")):   # a script's name
                names += argv[1:]
            if any(n.split(".")[0] in AGENTS for n in names):
                return True
        return False
    except Exception:
        return True
