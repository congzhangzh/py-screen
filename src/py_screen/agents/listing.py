"""pys-agents: which pys window runs which Claude Code session, and how it is doing.

  pys-agents [--json]                 every running claude: its window, title, state,
                                      context (tokens the last call held), compactions,
                                      model, name and folder
  pys-agents where [--json]           every window: its folder, the git branch @HEAD there
                                      (and whether it is a linked worktree), its changes
                                      against the upstream, and the agent in it if any
  pys-agents team [--group G] [--json]
                                      the windows of a product group (default: this
                                      window's, `pys group`), each with its role, from
                                      its name (`<context>-<role>-g<N>`: …-po-…, …-rel-…), so
                                      a member finds its product owner or release manager
  pys-agents --group G, where --group G
                                      only the windows of that group
  pys-agents to NAME... | --group G | --all [--json]
                                      whom a message goes to: each agent's window, its
                                      member name, its address (the Claude session name
                                      SendMessage takes) and its state; never the sender's
                                      own window; a NAME with no agent running is listed
                                      as not running
  pys-agents hold NAME TEXT           keep TEXT for a member that is not running; it gets
                                      it when it is back and names its window
                                      (pys title --agent "NAME ..."), or its next
                                      generation does (x-g2 for x-g1)
  pys-agents held [NAME] [--json]     what is held, for whom and since when; with a NAME
                                      its messages in full. It takes nothing
  pys-agents unhold NAME...           cancel what is held for NAME (kept in a file)
  pys-agents attach [WHO] [--group G] bring a claude that runs outside pys into a window:
                                      the window waits until it ends (/exit there), then
                                      resumes its session. WHO: a pid, a session name or
                                      id; default the claude this runs under
  pys-agents skills [--install [--dir DIR]]
                                      the agent skills that come with pys; --install links
                                      them into DIR (default ~/.claude/skills)

A claude belongs to a window when it runs under the window's shell; one outside pys shows
window `-`. Context and compactions come from its transcript, not from its screen, so they
need no status line of any kind.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

from .. import mail, utf8_pipes
from . import claude, gitinfo, procs

SKILLS = Path(__file__).parent / "skills"


def windows() -> list[dict]:
    try:
        return json.loads(procs.pys("ls", "--json")).get("windows", [])
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired):
        return []           # no pys server: every claude is outside pys


def agents() -> list[dict]:
    wins = windows()
    kids = procs.children_map()
    where: dict[int, dict] = {}
    for w in wins:
        for p in [w["pid"], *procs.descendants(w["pid"], kids)]:   # `pys new claude`: itself
            where.setdefault(p, w)
    out = []
    for pid, s in sorted(claude.live_sessions().items()):
        w = where.get(pid)
        t = claude.transcript(s.get("sessionId", ""))
        ctx = claude.context(t)
        out.append({
            "window": w["wid"] if w else None,
            "title": (w.get("name") if w else None),
            "agent_title": (w.get("agent_title") if w else None),
            "group": (w.get("group") if w else None),
            "titled_by_it": bool(w and w.get("agent_owner") == pid),
            "pid": pid, "session": s.get("sessionId"), "name": s.get("name"),
            "state": s.get("status"), "cwd": s.get("cwd"),
            "context_tokens": ctx.get("tokens"), "model": ctx.get("model"),
            "compactions": claude.compactions(t),
        })
    out.sort(key=lambda a: (a["window"] is None, a["window"] or 0, a["pid"]))
    return out


def where() -> list[dict]:
    """Every window with its folder and git state; a claude's own folder when one runs in
    it (its shell may sit elsewhere). The git calls run side by side: a slow repo costs its
    own timeout, not the sum."""
    wins = windows()
    kids = procs.children_map()
    live = claude.live_sessions()
    rows = []
    for w in wins:
        tree = [w["pid"], *procs.descendants(w["pid"], kids)]
        pid = next((p for p in tree if p in live), None)
        s = live.get(pid) if pid else None
        cwd = (s or {}).get("cwd") or procs.cwd(w["pid"]) or w.get("cwd")
        rows.append({"window": w["wid"], "title": w.get("name"), "group": w.get("group"),
                     "cwd": cwd, "session": s,
                     "agent": {"kind": "claude", "pid": pid, "name": s.get("name"),
                               "session": s.get("sessionId"), "state": s.get("status")}
                     if s else None})
    def works_in(r: dict) -> str:
        """An agent works where it last wrote inside a repo (its own words: the transcript);
        else, and for a plain window, its folder."""
        pl = claude.works_in(s) if (s := r.pop("session")) else None
        r["works_in"] = pl and pl["top"]
        return r["works_in"] or r["cwd"]

    with ThreadPoolExecutor(max_workers=8) as ex:
        folders = list(ex.map(works_in, rows))
        places = list(ex.map(gitinfo.place, folders))
        changes = list(ex.map(gitinfo.changes, folders))
    for r, pl, ch in zip(rows, places, changes):
        r["git"] = pl and {**pl, **(ch or {})}
    return rows


def table(head: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
    """Columns padded to their widest cell; the last one is left as it is."""
    t = [head, *rows]
    widths = [max(len(r[i]) for r in t) for i in range(len(head) - 1)]
    for r in t:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)) + "  " + r[-1])


ROLES = ("po", "rel", "rev", "comp", "dbg", "edu")   # the team rule's roles


def role(title: str | None) -> str | None:
    """A member's role from its title's first word, its name: `<context>-<role>-g<N>`
    (`product-a-po-g2 free` → po), or the older `<role>-<context>-g<N>` (`po-product-a-g2`),
    which a member keeps until its next resume. None for a title with no role in it."""
    parts = (title or "").split(" ", 1)[0].lower().split("-")
    if len(parts) < 2:
        return None
    # the part before g<N> (a context may have dashes of its own: product-a-po-g1)
    if len(parts) > 2 and re.fullmatch(r"g\d+", parts[-1]) and parts[-2] in ROLES:
        return parts[-2]
    return parts[0] if parts[0] in ROLES else None


SHARED = "shared"   # the group of the windows that serve every group (brain.SHARED)


def cmd_team(a) -> int:
    g = a.group
    if g is None:
        here = os.environ.get("PYS_WINDOW")
        mine = next((w for w in windows() if str(w["wid"]) == here), None) if here else None
        g = mine and mine.get("group")
        if not g:
            print("pys-agents: this window is in no group (pys group <name>); pass --group",
                  file=sys.stderr)
            return 1
    live = {r["window"]: r for r in agents() if r["window"] is not None}
    # the group's own windows, then those that serve every group (pys group shared: an
    # edu for all products), marked shared
    ws = windows()
    rows = [{"window": w["wid"], "role": role(w.get("name")), "title": w.get("name"),
             "agent": live.get(w["wid"]), "shared": w.get("group") != g}
            for w in [w for w in ws if w.get("group") == g] +
            ([w for w in ws if w.get("group") == SHARED] if g != SHARED else [])]
    if a.json:
        print(json.dumps({"group": g, "windows": rows}, indent=1, ensure_ascii=False))
        return 0
    if not rows:
        print(f"no window in group {g}")
        return 0
    print(f"group {g}:")
    table(("WIN", "ROLE", "TITLE", "AGENT"), [(
        str(r["window"]), (r["role"] or "-") + (" (shared)" if r["shared"] else ""),
        (r["title"] or "-")[:28],
        f"claude {ag['name'] or (ag['session'] or '')[:8]} ({ag['state'] or '-'})"
        if (ag := r["agent"]) else "-") for r in rows])
    return 0


def member(title: str | None) -> str | None:
    """A window's member name: its title's first word (`pys-po-g1 #12 busy` → pys-po-g1)."""
    w = (title or "").split(" ", 1)[0]
    return w or None


def own_window() -> int | None:
    here = os.environ.get("PYS_WINDOW")
    return int(here) if here and here.isdigit() else None


def recipients(names: list[str], group: str | None, every: bool,
               live: list[dict], me: int | None) -> tuple[list[dict], list[str]]:
    """The agents a message goes to, and the names that match no running agent. Only an
    agent in a pys window counts (one outside pys has no window to name it), never the
    sender's own window. A name matches a window's member name, its Claude session name or
    its number, ignoring case."""
    rows = [{"window": a["window"], "member": member(a.get("agent_title") or a["title"]),
             "address": a["name"],
             "session": a["session"], "state": a["state"], "group": a["group"]}
            for a in live if a["window"] is not None and a["window"] != me]
    if every:
        return rows, []
    if group is not None:
        return [r for r in rows if r["group"] == group], []
    out, missing = [], []
    for n in names:
        k = n.lower()
        hit = [r for r in rows if k in ((r["member"] or "").lower(), (r["address"] or "").lower(),
                                        str(r["window"]))]
        if not hit:
            missing.append(n)
        out += [r for r in hit if r not in out]
    return out, missing


def cmd_to(a) -> int:
    if sum((bool(a.names), a.group is not None, a.all)) != 1:
        print("pys-agents to: name the agents, or --group G, or --all (one of them)",
              file=sys.stderr)
        return 2
    rows, missing = recipients(a.names, a.group, a.all, agents(), own_window())
    if a.json:
        print(json.dumps({"to": rows, "not_running": missing}, indent=1, ensure_ascii=False))
        return 0
    if rows:
        table(("WIN", "MEMBER", "ADDRESS", "STATE"), [
            (str(r["window"]), r["member"] or "-", r["address"] or "-", r["state"] or "-")
            for r in rows])
        print("send it with SendMessage to each ADDRESS: it waits while one is busy")
    elif not missing:
        print("no agent to send to" + (f" in group {a.group}" if a.group else ""))
    for n in missing:
        print(f"{n}: not running; pys-agents hold {n} \"<text>\" keeps it until it is back")
    return 0


def sender() -> str:
    """Who holds a message: the sender's member name, from its window's title; else its
    Claude session's name; else its window."""
    me = own_window()
    if me is not None:
        w = next((w for w in windows() if w["wid"] == me), None)
        if w and (m := member(w.get("agent_title"))):
            return m
    pid = claude.agent_above(os.getpid())
    s = claude.live_sessions().get(pid) if pid else None
    if s and s.get("name"):
        return s["name"]
    return f"window {me}" if me is not None else "a process outside pys"


def cmd_hold(a) -> int:
    try:
        m = mail.hold(a.name, a.text, sender())
    except (ValueError, OSError) as e:
        print(f"pys-agents hold: {e}", file=sys.stderr)
        return 1
    name = a.name.lower()
    print(f"held for {name} from {m['from']}: it gets it when it names its window "
          f"(pys title --agent \"{name} ...\")")
    if hint := hold_hint(name, agents()):
        print(hint, file=sys.stderr)
    return 0


def hold_hint(name: str, live: list[dict]) -> str | None:
    """What to say when a message may wait for ever, or needn't wait: a session's name is not
    the member's, the member or its next generation runs now, or the name is no member's."""
    rows = [(r["member"].lower(), r) for r in recipients([], None, True, live, None)[0] if r["member"]]
    me = mail.GEN.match(name)
    for m, r in rows:
        g = mail.GEN.match(m)
        later = me and g and g[1] == me[1] and int(g[2]) > int(me[2])
        if m == name or later:
            return (f"note: {m} runs now, in window {r['window']}: send it there at once, "
                    f"SendMessage to {r['address']} (pys-agents unhold {name} takes this one back)")
    for m, r in rows:
        if (r["address"] or "").lower() == name:
            return (f"note: {name} is a Claude session's name; its member name is {m}: "
                    f"SendMessage to {r['address']}, or hold it for {m}")
    if not me:
        return (f"note: {name} is not a member name (<context>-<role>-g<N>): it waits until a "
                "window's agent title starts with exactly that word")
    return None


def cmd_held(a) -> int:
    if a.name:
        try:
            ms = mail.held(mail.check_name(a.name))
        except ValueError as e:
            print(f"pys-agents held: {e}", file=sys.stderr)
            return 1
        if a.json:
            print(json.dumps({"name": a.name.lower(), "messages": ms}, indent=1, ensure_ascii=False))
        else:
            print(mail.show(a.name.lower(), ms) if ms else f"nothing is held for {a.name.lower()}")
        return 0
    rows = [(n, ms) for n in mail.waiting() if (ms := mail.held(n))]
    if a.json:
        print(json.dumps([{"name": n, "count": len(ms), "since": ms[0].get("at"),
                           "from": sorted({m.get("from") or "?" for m in ms})} for n, ms in rows],
                         indent=1, ensure_ascii=False))
    elif not rows:
        print("nothing is held")
    else:
        table(("FOR", "N", "SINCE", "FROM"), [
            (n, str(len(ms)), ms[0].get("at") or "?",
             ", ".join(dict.fromkeys(m.get("from") or "?" for m in ms))) for n, ms in rows])
        print("pys-agents held NAME shows them, unhold NAME cancels them")
    return 0


def cmd_unhold(a) -> int:
    bad = 0
    for n in a.names:
        try:
            ms = mail.take(mail.check_name(n), kept="cancelled", by=sender())
        except (ValueError, OSError) as e:
            print(f"pys-agents unhold: {e}", file=sys.stderr)
            bad = 1
            continue
        print(f"{n.lower()}: {len(ms)} cancelled" + (
            f", kept in {mail.box() / (n.lower() + '.cancelled.jsonl')}" if ms else ""))
    return bad


def cmd_attach(a) -> int:
    from . import attach
    return attach.cmd_attach(a)


def cmd_where(a) -> int:
    rows = where()
    if a.group:
        rows = [r for r in rows if r["group"] == a.group]
    if a.json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        return 0
    if not rows:
        print("no pys server, or no window")
        return 0
    out = []
    for r in rows:
        g, ag = r["git"], r["agent"]
        if g:
            br = (g["branch"] or "detached") + (f" @{g['head']}" if g.get("head") else "")
            br += " (wt)" if g["worktree"] else ""
        folder = ("✎ " + short_path(r["works_in"])) if r.get("works_in") else short_path(r["cwd"])
        out.append((str(r["window"]), (r["title"] or "-")[:24], folder,
                    br if g else "-", gitinfo.state(g if g and "changed" in g else None),
                    f"claude {ag['name'] or ag['session'][:8]} ({ag['state'] or '-'})" if ag else "-"))
    table(("WIN", "TITLE", "FOLDER", "BRANCH", "STATE", "AGENT"), out)
    if any(r.get("works_in") for r in rows):
        print("✎ = the repo of the agent's latest writes (its transcript), not the folder it started in")
    if any(r["git"] and r["git"]["worktree"] for r in rows):
        print("(wt) = a linked worktree (git worktree add) of that repo")
    return 0


def short_path(p: str | None) -> str:
    from ..config import home_path
    return home_path(p) or "-"


def kilo(n: int | None) -> str:
    if n is None:
        return "-"
    return f"{n / 1000:.0f}k" if n < 1_000_000 else f"{n / 1_000_000:.2f}M"


def cmd_list(a) -> int:
    rows = agents()
    if getattr(a, "group", None):
        rows = [r for r in rows if r["group"] == a.group]
    if a.json:
        print(json.dumps(rows, indent=1, ensure_ascii=False))
        return 0
    if not rows:
        print("no Claude Code session is running")
        return 0
    table(("WIN", "TITLE", "GROUP", "STATE", "CTX", "COMPACT", "MODEL", "NAME", "FOLDER"), [(
        "-" if r["window"] is None else str(r["window"]),
        (r["title"] or "-")[:24], r["group"] or "-", r["state"] or "-", kilo(r["context_tokens"]),
        "-" if r["compactions"] is None else str(r["compactions"]),
        (r["model"] or "-").removeprefix("claude-"), (r["name"] or "-")[:20],
        short_path(r["cwd"])) for r in rows])
    return 0


def cmd_skills(a) -> int:
    names = sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md"))
    if not a.install:
        for n in names:
            print(f"{n:<14} {SKILLS / n}")
        print("install with: pys-agents skills --install   (links them into ~/.claude/skills)")
        return 0
    dest = Path(os.path.expanduser(a.dir))
    dest.mkdir(parents=True, exist_ok=True)
    for n in names:
        src, link = SKILLS / n, dest / n
        other = pys_skill_target(link, n)
        if is_link(link) and os.path.realpath(link) == os.path.realpath(src):
            print(f"  {n}: already linked")
        elif other and not link.exists():
            # a link to a pys install that is gone (uninstalled, a moved bundle): ours to renew
            remove_link(link)
            print(f"  {n}: relinked {link} → {src}{make_link(src, link)} (was {other}, now gone)")
        elif other:
            print(f"  {n}: linked to another pys install ({other}); to use this one instead, "
                  f"remove {link} and run this again")
        elif link.exists() or is_link(link):
            # never replace a skill of the same name: it may be the user's own version
            print(f"  {n}: {link} exists and is not ours; left as it is")
        else:
            how = make_link(src, link)
            print(f"  {n}: linked {link} → {src}{how}")
    return 0


def pys_skill_target(link: Path, name: str) -> str | None:
    """Where a link points when that is a pys install's own copy of this skill
    (…/py_screen/agents/skills/<name>), else None."""
    if not is_link(link):
        return None
    try:
        target = os.readlink(link)                  # a symlink's or a junction's target
    except OSError:
        return None
    t = target.removeprefix("\\\\?\\")             # Windows' \\?\ long-path prefix
    parts = [x.lower() for x in Path(t).parts[-4:]]
    return t if parts == ["py_screen", "agents", "skills", name.lower()] else None


def remove_link(link: Path) -> None:
    """Remove the link itself, never what it points to (a junction is a directory entry)."""
    try:
        os.unlink(link)
    except OSError:
        os.rmdir(link)


def is_link(p: Path) -> bool:
    return p.is_symlink() or p.is_junction()


def make_link(src: Path, link: Path) -> str:
    """A symlink; on Windows, where one needs Developer Mode or an administrator, a directory
    junction when it is refused (any user may make one, and it reads the same)."""
    try:
        link.symlink_to(src, target_is_directory=True)
        return ""
    except OSError:
        if sys.platform != "win32":
            raise
    import _winapi
    _winapi.CreateJunction(str(src), str(link))
    return " (a junction)"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pys-agents", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="one object per claude")
    ap.add_argument("--group", help="only the windows of this product group")
    ap.set_defaults(f=cmd_list)
    sp = ap.add_subparsers(dest="cmd")
    p = sp.add_parser("ls", help="the default: list the agents")
    p.add_argument("--json", action="store_true")
    p.add_argument("--group", help="only the windows of this product group")
    p.set_defaults(f=cmd_list)
    p = sp.add_parser("where", help="every window: folder, git branch, worktree, changes, agent")
    p.add_argument("--json", action="store_true")
    p.add_argument("--group", help="only the windows of this product group")
    p.set_defaults(f=cmd_where)
    p = sp.add_parser("team", help="the windows of a product group, with their roles (and the shared ones)")
    p.add_argument("--group", help="default: the group of the window this runs in")
    p.add_argument("--json", action="store_true")
    p.set_defaults(f=cmd_team)
    p = sp.add_parser("to", help="whom a message goes to: names, a group, or every other agent")
    p.add_argument("names", nargs="*", metavar="NAME",
                   help="a member name (the title's first word), a Claude session name or a window")
    p.add_argument("--group", help="every agent in this product group")
    p.add_argument("--all", action="store_true", help="every agent but this window's")
    p.add_argument("--json", action="store_true")
    p.set_defaults(f=cmd_to)
    p = sp.add_parser("hold", help="keep a message for a member that is not running")
    p.add_argument("name")
    p.add_argument("text")
    p.set_defaults(f=cmd_hold)
    p = sp.add_parser("held", help="the messages held: for whom, since when, from whom")
    p.add_argument("name", nargs="?", help="show this member's messages in full")
    p.add_argument("--json", action="store_true")
    p.set_defaults(f=cmd_held)
    p = sp.add_parser("unhold", help="cancel the messages held for a name")
    p.add_argument("names", nargs="+", metavar="NAME")
    p.set_defaults(f=cmd_unhold)
    p = sp.add_parser("attach", help="bring a claude that runs outside pys into a pys window")
    p.add_argument("who", nargs="?", metavar="WHO",
                   help="its pid, session name or session id (default: the claude this runs under)")
    p.add_argument("--group", help="the product group of its window")
    p.set_defaults(f=cmd_attach)
    p = sp.add_parser("skills", help="the agent skills that come with pys")
    p.add_argument("--install", action="store_true")
    p.add_argument("--dir", default="~/.claude/skills")
    p.set_defaults(f=cmd_skills)
    a = ap.parse_args(argv)
    utf8_pipes()
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
