"""py-screen: a terminal workspace of my own. CLI entry point `pys`."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

from . import platform, proto
from .platform import alive


def ensure_server(timeout: float = 5.0) -> None:
    """Start the keeper (which starts the brain) unless a brain already answers."""
    if alive(proto.brain_sock()):
        return
    if not alive(proto.keeper_sock()):
        platform.start_detached([sys.executable, "-m", "py_screen", "_keeper"],
                                proto.runtime_dir() / "server.log")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if alive(proto.brain_sock()):
            return
        time.sleep(0.02)
    sys.exit(f"pys: server did not start; see {proto.runtime_dir() / 'server.log'}")


def nested_in() -> str | None:
    """The window this process runs in, if attaching would show that window's own session
    inside it: keys typed there go to the brain, back to this window, to the inner client
    and to the brain again, so the window stops answering. PYS_WINDOW and PYS_SESSION come
    from the keeper (keeper.spawn). A keeper started before PYS_SESSION existed sets only
    PYS_WINDOW; that window's own session is then the one PYS_DIR picks, so it counts too.
    Another session (another PYS_DIR) may be nested; only its prefix key needs care."""
    wid = os.environ.get("PYS_WINDOW")
    if wid is None:
        return None
    mine = os.environ.get("PYS_SESSION")
    if mine is None or os.path.realpath(mine) == os.path.realpath(proto.runtime_dir()):
        return wid
    return None


def utf8_pipes() -> None:
    """What the pys commands print into a pipe or a file is UTF-8, on every system and every
    Python: `pys ls --json` read by a script, `pys capture` by an agent. Python 3.14 would
    use the locale's code page on Windows (GBK on a Chinese one), which garbles what the
    reader decodes as UTF-8 and fails on a title it has no character for; 3.15 is UTF-8
    already (PEP 686). A console is left alone: Python writes to it in UTF-16."""
    for s in (sys.stdout, sys.stderr):
        try:
            if not s.isatty() and s.encoding.lower().replace("-", "") != "utf8":
                s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def rpc(**msg) -> dict:
    reply = asyncio.run(proto.rpc(msg))
    if not reply.get("ok"):
        sys.exit(f"pys: {reply.get('error')}")
    return reply


def new_env(pairs: list[str]) -> dict:
    """`pys new --env K=V …` as the rpc's env (nothing when none): K a name with no "=",
    neither may hold a NUL (an environment block can't). An error names K, never V."""
    env: dict[str, str] = {}
    for pair in pairs:
        k, eq, v = pair.partition("=")
        if not eq or not k or "\0" in pair:
            sys.exit(f"pys new: --env takes K=V, a name, \"=\", a value (got {k or pair[:1]!r}…)")
        env[k] = v
    return {"env": env} if env else {}


def main() -> None:
    if sys.argv[1:2] == ["_watch"]:              # a watch window's own command (watch.py)
        from . import watch
        utf8_pipes()
        sys.exit(watch.main(sys.argv[2:]))
    p = argparse.ArgumentParser(prog="pys", description="py-screen: a terminal workspace")
    p.add_argument("--version", action="store_true", help="which py-screen this is")
    sub = p.add_subparsers(dest="cmd")
    at = sub.add_parser("attach", help="attach, starting the server if needed (default)",
                        description="Every client has its own current window and splits. The "
                        "windows a client shows take its size while it is the client used last "
                        "(as tmux's window-size latest).")
    at.add_argument("--guest", action="store_true",
                    help="a second screen (a phone, a web terminal): it never resizes a window "
                         "another client shows; it sees that one cropped")
    ls = sub.add_parser("ls", help="list windows")
    ls.add_argument("--json", action="store_true")
    s = sub.add_parser("send", help="type text into a window")
    s.add_argument("wid", type=int)
    s.add_argument("text")
    s.add_argument("--enter", action="store_true", help="append a carriage return")
    t = sub.add_parser("title", help="name a window (a title set by hand with prefix , wins)",
                       description="Set, clear or print a window's agent title: it is shown "
                       "instead of the app's own title, and a title set by hand (prefix ,) "
                       "is shown instead of it. With no text and no --clear, print it.")
    t.add_argument("text", nargs="?")
    t.add_argument("--wid", type=int, help="the window (default: the one this runs in)")
    t.add_argument("--clear", action="store_true")
    to = t.add_mutually_exclusive_group()
    to.add_argument("--owner", type=int, metavar="PID",
                    help="drop the title when this process ends (e.g. $PPID in an agent's "
                    "tool shell); without it, the title stays until cleared")
    to.add_argument("--agent", action="store_true",
                    help="the owner is the Claude Code session this runs under, found by its "
                    "session file: right on every system (in Windows' Git Bash $PPID is not "
                    "claude's pid)")
    gr = sub.add_parser("group", help="put a window in a product group (its own status line)",
                        description="Put a window in a product group: all the windows that "
                        "work for one product, shown together on the status line (on one row "
                        "while it holds them, else a line per group). With no name and no "
                        "--clear, print its group; --list prints every group's windows.")
    gr.add_argument("name", nargs="?", help="letters, digits, . _ -; at most 16")
    gr.add_argument("--wid", type=int, help="the window (default: the one this runs in)")
    gr.add_argument("--clear", action="store_true")
    gr.add_argument("--list", action="store_true", help="every group and its windows")
    at = sub.add_parser("attn", help="mark a window as wanting you (its tab turns red or green)",
                        description="Mark a window as wanting you: ask (it can't go on "
                        "without you; red) or done (it finished and waits; green). Switching "
                        "to the window clears it; the window you are looking at is never "
                        "marked. A bell or a notification (OSC 9, 777) from the app marks it "
                        "ask by itself. With no level and no --clear, print its mark.")
    at.add_argument("level", nargs="?", choices=("ask", "done"))
    at.add_argument("--why", help="what it waits for, shown with the mark")
    at.add_argument("--wid", type=int, help="the window (default: the one this runs in)")
    at.add_argument("--clear", action="store_true")
    st = sub.add_parser("status", help="show what a program in a window is doing, as a sign on "
                        "its tab (voice: playing or muted)",
                        description="Set, clear or print a window's statuses: a sign on its tab "
                        "while it lasts. pys shows voice playing (a speaker; a click mutes) and "
                        "voice muted (a click unmutes); any other kind or state is kept and "
                        "listed by `pys ls --json`, with no sign. With no state and no --clear, "
                        "print them.")
    st.add_argument("kind", nargs="?", help="what it is about: voice")
    st.add_argument("state", nargs="?", help="playing, muted")
    st.add_argument("--clear", action="store_true",
                    help="take it off (with --owner: only if that process set it)")
    st.add_argument("--id", help="the program's own name for what the sign stands for; a click "
                    "passes it on (voice: Samvada's session)")
    st.add_argument("--wid", type=int, help="the window (default: the one this runs in)")
    sto = st.add_mutually_exclusive_group()
    sto.add_argument("--owner", type=int, metavar="PID", help="take it off when this process ends")
    sto.add_argument("--agent", action="store_true",
                     help="the owner is the Claude Code session this runs under, if there is one")
    vo = sub.add_parser("voice", help="let a window's programs have your terminal speak",
                        description="Allow a window's voice messages, or deny them again: a "
                        "program in it can then have the terminal you attached from speak a "
                        "sentence, if that terminal can. Off in every window until you allow "
                        "it, or with VOICE = True in the config, on until you deny it. With neither, print which it is.")
    vo.add_argument("what", nargs="?", choices=("allow", "deny"))
    vo.add_argument("--wid", type=int, help="the window (default: the one this runs in)")
    c = sub.add_parser("capture", help="print a window's screen")
    c.add_argument("wid", type=int, nargs="?")
    c.add_argument("--history", action="store_true", help="the scrollback first, then the screen")
    c.add_argument("--json", action="store_true")
    n = sub.add_parser("new", help="new window, optionally running a command")
    n.add_argument("--select", action="store_true")
    n.add_argument("--group", metavar="G",
                   help="its product group; by default the group of the window this runs in "
                        "(\"\" for none)")
    n.add_argument("--env", action="append", default=[], metavar="K=V",
                   help="set K=V in the new window's process only (repeatable); never "
                        "logged, never kept: a restored window doesn't get it back")
    n.add_argument("argv", nargs=argparse.REMAINDER)
    sel = sub.add_parser("select", help="show a window")
    sel.add_argument("wid", type=int)
    sub.add_parser("reload", help="restart the brain; shells keep running")
    sub.add_parser("kill", help="end the session and every window")
    sub.add_parser("sample-config", help="print a sample ~/.config/pys/config.py")
    dr = sub.add_parser("doctor", help="where the config is, and a check of it: it loads as the "
                        "brain loads it, each widget runs once, typos are named")
    dm = dr.add_mutually_exclusive_group()
    dm.add_argument("--init", action="store_true", help="write the sample config (never over yours)")
    dm.add_argument("--reset", action="store_true",
                    help="keep yours as config.py.<time>, then write the sample")
    su = sub.add_parser("setup", help="everything for AI agents in one step (config with "
                        "snapshots, skills, the hook that tells each claude it is in pys); "
                        "a dry run without --yes")
    su.add_argument("--yes", action="store_true", help="do it")
    up = sub.add_parser("update", help="look for a newer py-screen, show it, and install it if "
                        "you say so",
                        description="Read PyPI's public list, show the installed and the newest "
                        "version and what is new, and ask. On yes: check who built the package "
                        "(its signature), install it with uv, and compare what was installed. "
                        "Your windows stay; prefix R loads it. A pys that uv didn't install is "
                        "never touched: it says what to run.")
    um = up.add_mutually_exclusive_group()
    um.add_argument("--check", action="store_true", help="only look")
    um.add_argument("--back", action="store_true", help="go back to the version before")
    up.add_argument("--yes", action="store_true", help="don't ask")
    up.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("files", help="every file and folder pys uses on this machine, and what "
                   "each is")
    sub.add_parser("_update_look")
    sub.add_parser("_keeper")
    sub.add_parser("_brain")
    a = p.parse_args()
    utf8_pipes()     # the server log too: the keeper and brain write it as stderr

    if a.version:
        from . import about
        print(f"py-screen {about.version()}")
        return
    if a.cmd in ("update", "_update_look"):
        from . import update
        sys.exit(update.quiet_look() if a.cmd == "_update_look" else
                 update.main(a.check, a.yes, a.back, a.window))
    if a.cmd == "files":
        from . import settings
        for state, kind, where, what in settings.files() + settings.data_files():
            print(f"{state} {kind:<8} {where}\n             {what}")
        return
    if a.cmd == "setup":                         # the agent tools, imported only here
        from .agents import setup
        sys.exit(setup.main(["--yes"] if a.yes else []))
    if a.cmd == "doctor":
        from . import doctor
        sys.exit(doctor.cmd_init(a.reset) if a.init or a.reset else doctor.cmd_check())
    if a.cmd == "sample-config":                   # the file ships in the wheel, next to us
        from pathlib import Path
        sys.stdout.write((Path(__file__).parent / "sample_config.py").read_text(encoding="utf-8"))
    elif a.cmd == "_keeper":
        from . import keeper
        keeper.main()
    elif a.cmd == "_brain":
        from . import brain
        brain.main()
    elif a.cmd in (None, "attach"):
        if (wid := nested_in()) is not None:
            sys.exit(f"pys: already inside this session (window {wid}); attaching here would "
                     "show it inside itself. Use prefix c for a new window, or another "
                     "session with PYS_DIR=<dir> pys.")
        if not os.isatty(0):
            sys.exit("pys: attach needs a terminal")
        ensure_server()
        from . import client
        reason = asyncio.run(client.attach(guest=getattr(a, "guest", False)))
        print({"detached": "[detached]", "bye": "[session ended]"}.get(
            reason, f"[connection {reason}]"))
    else:
        if a.cmd == "new":
            ensure_server()
        if a.cmd == "title":
            if a.clear and a.text is not None:
                sys.exit("pys: title takes text or --clear, not both")
            if (a.owner is not None or a.agent) and a.text is None:
                sys.exit("pys: --owner and --agent go with a title's text")
            if a.agent:
                from .agents import claude
                a.owner = claude.agent_above(os.getpid())
                if a.owner is None:
                    sys.exit("pys: no Claude Code session above this process "
                             f"(no {claude.home() / 'sessions'}/<pid>.json of an ancestor); "
                             "pass --owner PID")
        if a.cmd == "status":
            if a.clear and (a.state or not a.kind):
                sys.exit("pys: status takes a kind and a state, or a kind and --clear")
            if a.agent:                          # none above it: no owner, it stays till cleared
                from .agents import claude
                a.owner = claude.agent_above(os.getpid())
        if a.cmd == "attn" and a.clear and a.level:
            sys.exit("pys: attn takes a level or --clear, not both")
        if a.cmd == "group" and a.clear and a.name:
            sys.exit("pys: group takes a name or --clear, not both")
        if a.cmd == "group" and a.list and a.wid is None and nested_in() is None:
            a.wid = rpc(cmd="ls")["current"]     # --list reads every group: any window does
        if a.cmd in ("title", "attn", "group", "status", "voice"):
            if a.wid is None:
                if (here := nested_in()) is None:
                    sys.exit("pys: not inside a window of this session; pass --wid")
                a.wid = int(here)
        r = {
            "ls": lambda: rpc(cmd="ls"),
            "send": lambda: rpc(cmd="send", wid=a.wid, text=a.text + ("\r" if a.enter else "")),
            "capture": lambda: rpc(cmd="capture", history=a.history,
                                   **({} if a.wid is None else {"wid": a.wid})),
            "new": lambda: rpc(cmd="new", argv=[x for x in a.argv if x != "--"] or None,
                               cwd=os.getcwd(), select=a.select, **new_env(a.env),
                               **({} if a.group is None else {"group": a.group}),
                               **({"from": int(w)} if (w := nested_in()) else {})),
            "select": lambda: rpc(cmd="select", wid=a.wid),
            "title": lambda: rpc(cmd="title", wid=a.wid,
                                 **({"text": None} if a.clear else
                                    {} if a.text is None else {"text": a.text,
                                                               "owner": a.owner})),
            "attn": lambda: rpc(cmd="attn", wid=a.wid,
                                **({"level": None} if a.clear else
                                   {} if a.level is None else {"level": a.level,
                                                               "why": a.why or ""})),
            "status": lambda: rpc(cmd="status", wid=a.wid, kind=a.kind, owner=a.owner,
                                  **({"state": None} if a.clear else
                                     {} if a.state is None else {"state": a.state, "id": a.id})),
            "group": lambda: rpc(cmd="group", wid=a.wid,
                                 **({"group": None} if a.clear else
                                    {} if a.name is None else {"group": a.name})),
            "voice": lambda: rpc(cmd="voice", wid=a.wid,
                                 **({} if a.what is None else {"allow": a.what == "allow"})),
            "reload": lambda: rpc(cmd="reload"),
            "kill": lambda: rpc(cmd="kill"),
        }[a.cmd]()
        if a.cmd == "ls" and not a.json:
            for w in r["windows"]:
                mark = "*" if w["wid"] == r["current"] else " "
                print(f"{mark}{w['wid']:>3}  {w['name']:<20} {w['cwd'] or ''}")
        elif a.cmd == "capture" and a.json:
            print(json.dumps(r))
        elif a.cmd == "capture":
            print("\n".join(line.rstrip() for line in (r.get("history") or []) + r["lines"]))
        elif a.cmd == "title" and a.text is None and not a.clear:
            print(r["agent_title"] or "")
        elif a.cmd == "title" and r["agent_title"] and r["title"]:
            print(f"pys: window {r['wid']} has a title set by hand, {r['title']!r}; "
                  "it is shown instead", file=sys.stderr)
        elif a.cmd == "group" and a.list:
            for g, wids in r["groups"].items():
                print(f"{g}: {' '.join(map(str, wids))}")
        elif a.cmd == "group" and a.name is None and not a.clear:
            print(r["group"] or "")
        elif a.cmd == "voice" and a.what is None:
            print("allowed" if r["allowed"] else "not allowed")
        elif a.cmd == "status" and a.state is None and not a.clear:
            for k, v in r["status"].items():
                if a.kind in (None, k):
                    print(f"{k}: {v}")
        elif a.cmd == "attn" and a.level is None and not a.clear:
            print(f"{r['attn']}: {r['attn_why']}" if r["attn"] else "")
        elif a.cmd == "attn" and a.level and not r["attn"] and r["focused"]:
            print(f"pys: window {r['wid']} is the one you are looking at; not marked",
                  file=sys.stderr)
        elif a.cmd in ("ls", "new"):
            print(json.dumps(r))
        if a.cmd == "title" and a.owner is not None and r.get("agent_title"):
            # an agent names its window as it starts: the messages held for that member
            # while it was not running (pys-agents hold) are its now
            from . import mail
            name = r["agent_title"].split(" ", 1)[0]
            running = {(w.get("agent_title") or "").split(" ", 1)[0].lower()
                       for w in rpc(cmd="ls")["windows"]} if mail.earlier(name) else set()
            for held_for, ms in mail.take_all(name, running):
                print(mail.show(held_for, ms, name if held_for != name else None))
