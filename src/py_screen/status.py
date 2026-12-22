"""A window's statuses (`pys status <kind> <state>`): what a program in it is doing right now,
shown as a small sign on its tab, as a browser marks the tab that plays sound. A program sets
one and clears it; one with an owner goes when that process ends. Several kinds can be on at
once. A kind or state pys has no sign for is kept and listed (`pys ls --json`), never an error,
so a program may be newer than pys.

A sign can be a button. pys itself knows the few commands a click may run (ACTIONS); the
program that sets a status only gives its own name for what the sign stands for (`--id`), which
goes to that command as an environment value. So nothing a program sets can choose a command."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass

# Emoji are two cells wide in every terminal (East Asian Width: Wide).
SIGNS = {("voice", "playing"): "\U0001f50a", ("voice", "muted"): "\U0001f507"}
WORD = re.compile(r"[a-z][a-z0-9-]{0,15}")       # a kind, a state
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
KINDS_MAX = 8                                    # statuses one window can hold
ACTION_TIMEOUT = 10.0                            # seconds a click's command may take

# (kind, state) → what a click on its sign runs. Samvada says its new state itself, through
# `pys status`, so the sign shows what is true and not what the click hoped for.
ACTIONS = {
    ("voice", "playing"): ("samvada", "--session", "mute", "from its tab in pys"),
    ("voice", "muted"): ("samvada", "--session", "unmute"),
}
ID_ENV = {"voice": "SAMVADA_SESSION"}            # where that command reads the id


@dataclass
class Status:
    state: str
    id: str | None = None
    owner: int | None = None
    owner_start: str | None = None               # platform.proc_start's token for owner


def sign(statuses: dict[str, Status]) -> str:
    """The signs of a window's statuses, side by side ("" for none)."""
    return "".join(SIGNS.get((k, s.state), "") for k, s in sorted(statuses.items()))


def hit(statuses: dict[str, Status], cell: int) -> str | None:
    """The kind whose sign covers this cell of sign()'s text."""
    for k, s in sorted(statuses.items()):
        if (k, s.state) in SIGNS:
            if 0 <= cell < 2:
                return k
            cell -= 2
    return None


def action(kind: str, s: Status) -> tuple[str, ...] | None:
    """What a click on this sign runs; None: it is no button (no such action, or its
    program gave no id), so the click goes to the tab."""
    return ACTIONS.get((kind, s.state)) if s.id else None


def find(program: str) -> str | None:
    """The program on PATH, or where uv and pipx put one (a brain started from a desktop
    or at login may have a PATH without that folder)."""
    return shutil.which(program) or shutil.which(
        program, path=os.path.join(os.path.expanduser("~"), ".local", "bin"))


def action_env(kind: str, s: Status, wid: int, session: str) -> dict[str, str]:
    """The environment of a click's command: as if it ran in that window, for that id."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDE_CODE_SESSION_ID", "SPEAK_SESSION")}
    env.update({ID_ENV[kind]: s.id or "", "PYS_WINDOW": str(wid), "PYS_SESSION": session})
    return env
