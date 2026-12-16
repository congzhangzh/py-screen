"""The client: raw terminal in, rendered frames out. Survives a brain reload by
reconnecting, so `pys reload` looks like a redraw, not a detach."""

from __future__ import annotations

import asyncio
import os
import time

from . import mouse, platform, proto

RESET = ("\x1b[?2026l\x1b[0m\x1b[?7h\x1b[?1l\x1b[?2004l\x1b[?1000l\x1b[?1002l\x1b[?1003l"
         "\x1b[?1006l\x1b[?1004l\x1b[?25h\x1b[?1049l")
RECONNECT_FOR = 10.0

# Ctrl-D ends a program, its shell and with it a terminal's tab; the terminal then shows the
# next tab. When that one is pys, the presses still coming (one too many, or the key held
# down) ended the agent in its window and then its shell. So the terminal reports its focus
# (?1004), and the Ctrl-Ds right after it came are dropped: for LATE s, longer while they
# keep coming (less than LATE_GAP s apart), LATE_MAX s at most. Any other key ends that: from
# there on it is the person in front of pys who types.
LATE = 1.0
LATE_GAP = 0.4
LATE_MAX = 3.0
FOCUS_IN, FOCUS_OUT, EOF = b"\x1b[I", b"\x1b[O", b"\x04"


class LateEOF:
    """What the terminal sends, without its focus reports (pys's windows never get them) and
    without the Ctrl-Ds meant for the tab that was in front before."""

    def __init__(self) -> None:
        self.until = self.max = 0.0

    def feed(self, data: bytes, now: float) -> tuple[bytes, int]:
        """The keys to send on, and how many Ctrl-Ds were dropped."""
        out, dropped = b"", 0
        for i, part in enumerate(data.replace(FOCUS_OUT, b"").split(FOCUS_IN)):
            if i:                                 # a focus report came before this part
                self.until, self.max = now + LATE, now + LATE_MAX
            if not part or now >= min(self.until, self.max):
                out += part
                continue
            keys = part.lstrip(EOF)
            if n := len(part) - len(keys):
                dropped += n
                self.until = max(self.until, now + LATE_GAP)
            if keys and not mouse.has_report(keys):
                self.until = 0.0
            out += keys
        return out, dropped


async def connect() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await platform.connect(proto.brain_sock(), limit=1 << 22)


async def attach(guest: bool = False) -> str:
    """Attach until detached or the session ends; return the reason. A guest never sizes
    a window another client shows (the brain's size_windows)."""
    term = platform.RawTerm()
    size = term.size
    writer: asyncio.StreamWriter | None = None
    late = LateEOF()

    def on_keys(data: bytes) -> None:
        data, dropped = late.feed(data, time.monotonic())
        if writer and not writer.is_closing():
            if dropped:                           # the status line says so (an older brain: no)
                writer.write(proto.pack_ctl({"op": "late_eof", "n": dropped}))
            if data:
                writer.write(proto.pack(proto.DATA, 0, data))

    def on_resize() -> None:
        if writer and not writer.is_closing():
            cols, rows = size()
            writer.write(proto.pack_ctl({"op": "resize", "cols": cols, "rows": rows}))

    term.enter()
    term.write(b"\x1b[?1049h\x1b[?1004h")
    term.start(on_keys, on_resize)
    reason = "lost"
    try:
        while True:
            try:
                reader, writer = await connect()
            except OSError:
                reason = "lost"
                break
            cols, rows = size()
            writer.write(proto.pack_ctl({"op": "attach", "cols": cols, "rows": rows,
                                         "cwd": os.getcwd(),
                                         "prefix": os.environ.get("PYS_PREFIX"),
                                         "in_screen": bool(os.environ.get("STY")),
                                         "guest": guest}))
            reason = "lost"
            try:
                while True:
                    kind, _, body = await proto.read_frame(reader)
                    if kind == proto.DATA:
                        term.write(body)  # type: ignore[arg-type]
                    elif body.get("op") in ("detached", "bye", "reloading"):  # type: ignore[union-attr]
                        reason = body["op"]  # type: ignore[index]
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            writer.close()
            if reason not in ("reloading", "lost"):
                break
            if not await wait_for_brain():
                break
    finally:
        term.write(RESET.encode())
        term.leave()
    return reason


async def wait_for_brain() -> bool:
    """A brain reload or crash: the keeper starts a new one within a second or so."""
    deadline = asyncio.get_running_loop().time() + RECONNECT_FOR
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.05)
        try:
            _, w = await connect()
            w.close()
            return True
        except OSError:
            continue
    return False
