"""Bring a Claude Code session that runs outside pys into a pys window.

    pys-agents attach [WHO] [--group G]

A running program can't change its terminal, but its session can go on elsewhere: Claude
Code keeps the conversation on disk, and `claude --resume <id>` opens it again. Two claudes
on one session would both write to it, so the old one must end first. `attach` opens a pys
window that waits for that (this module, run as `python -m py_screen.agents.attach <pid>`):
the user types /exit in the old terminal, or closes it, and the session goes on in the window,
in its folder and with the flags it was started with. pys never ends the old claude itself.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .. import platform
from . import claude, procs, reopen
from .sessions import claude_session, keep_env

POLL = 0.3


def own_env(pid: int) -> dict[str, str]:
    """This environment without what Claude Code adds for the commands it runs (CLAUDECODE,
    its session id, its socket and token): a pys server started from here would hand them to
    every window. A variable the claude itself was started with is the user's, and stays."""
    names = [k for k in os.environ if k.startswith("CLAUDE") or k == "AI_AGENT"]
    theirs = procs.environ(pid, names)
    return {**{k: v for k, v in os.environ.items() if k not in names}, **theirs}


def find(who: str | None, live: dict[int, dict]) -> tuple[int | None, str]:
    """The claude meant: the one this runs under, or WHO (its pid, its session's name, or
    the start of its session id); else None and what to tell the user."""
    if who is None:
        pid = claude.agent_above(os.getpid())
        return pid, "" if pid else "no Claude Code session above this process; say which one"
    k = who.lower()
    hits = [p for p, s in live.items() if k == str(p) or k == (s.get("name") or "").lower()
            or (len(k) >= 8 and str(s.get("sessionId", "")).lower().startswith(k))]
    if len(hits) == 1:
        return hits[0], ""
    return None, (f"{who}: {len(hits)} sessions match; give the pid" if hits
                  else f"{who}: no such Claude Code session runs")


def waiting_window(pid: int, wins: list[dict]) -> int | None:
    """The window that waits for this claude already: a second one would resume it twice."""
    want = ["py_screen.agents.attach", str(pid)]
    return next((w["wid"] for w in wins if (w.get("cmd") or [])[-2:] == want), None)


def resume_argv(last: dict) -> list[str]:
    """`claude <its flags> --resume <id>`; without --resume when it never had a
    conversation (no transcript: there is nothing to resume, and claude would refuse)."""
    argv = reopen.agent_argv({"agent": last}) or ["claude"]
    return argv if claude.transcript(last["session"]) else argv[:-2]


def main(argv: list[str] | None = None) -> int:
    """The window's first process: wait for the claude to end, then go on with its session."""
    argv = sys.argv[1:] if argv is None else argv
    pid = int(argv[0])
    keys = keep_env()
    start = platform.proc_start(pid)
    last = claude_session(pid, keys)
    cmd, extra = None, {}
    if start is None or last is None:
        print(f"no Claude Code session with pid {pid} any more")
    else:
        print(f"waiting for the claude outside pys: {last['name'] or last['session'][:8]}, "
              f"pid {pid}, in {last['cwd']}\n"
              "type /exit there (or close that terminal): its session goes on here.\n"
              "Ctrl-C here: leave it where it is.", flush=True)
        try:
            # its session file as of its last moment: /clear starts another session
            while platform.proc_start(pid) == start and procs.alive(pid):
                s = claude.session_of(pid)
                if s and s["sessionId"] != last["session"]:
                    last = claude_session(pid, keys) or last
                time.sleep(POLL)
            cmd, extra = resume_argv(last), last.get("env") or {}
            print("it ended; going on: " + " ".join(cmd))
        except KeyboardInterrupt:
            print("\nleft where it is; this is a plain shell now")
    cwd = (last or {}).get("cwd") or str(Path.home())
    try:
        os.chdir(cwd)
    except OSError:
        print(f"folder gone: {cwd}")
        os.chdir(Path.home())
    sys.stdout.flush()
    return reopen.run(cmd, extra)


def cmd_attach(a) -> int:
    def fail(why: str) -> int:
        print(f"pys-agents attach: {why}", file=sys.stderr)
        return 1

    from .listing import agents, windows
    live = claude.live_sessions()
    pid, why = find(a.who, live)
    if pid is None:
        out = [r for r in agents() if r["window"] is None]
        for r in out:
            why += f"\n  pid {r['pid']}  {r['name'] or '-'}  {r['session']}  {r['cwd']}"
        return fail(why)
    s = live.get(pid) or {}
    if (w := next((r["window"] for r in agents() if r["pid"] == pid), None)) is not None:
        print(f"it runs in pys already, window {w}")
        return 0
    if s.get("kind", "interactive") != "interactive" or s.get("entrypoint", "cli") != "cli":
        return fail(f"pid {pid} has no terminal of its own ({s.get('kind')}, "
                    f"{s.get('entrypoint')}): there is nothing to move")
    wins = windows()
    wid = waiting_window(pid, wins)
    if wid is None:
        cfg = os.environ.get("CLAUDE_CONFIG_DIR")
        try:
            r = json.loads(procs.pys(
                "new", "--group", a.group or "", *(["--env", f"CLAUDE_CONFIG_DIR={cfg}"] if cfg else []),
                "--", sys.executable, "-m", "py_screen.agents.attach", str(pid), env=own_env(pid)))
            wid = r["wid"]
        except (RuntimeError, ValueError, KeyError) as e:
            return fail(str(e))
        new = next((w for w in windows() if w["wid"] == wid), None)
        if new:                    # until the agent names the window itself, as after a restore
            procs.pys("title", "--wid", str(wid), "--owner", str(new["pid"]),
                      f"↺{s.get('name') or 'claude'}"[:28], check=False)
    try:
        if not json.loads(procs.pys("ls", "--json")).get("clients"):
            procs.pys("select", str(wid), check=False)    # nobody looks: the next attach shows it
    except (RuntimeError, ValueError):
        pass
    print(f"window {wid} waits for this session. Type /exit in the claude's own terminal (or "
          f"close it) and the session goes on in window {wid}; `pys attach` shows it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
