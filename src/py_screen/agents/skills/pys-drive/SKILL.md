---
name: pys-drive
description: Work inside py-screen (pys), the terminal multiplexer, as an agent - name your own window so the user sees what it is for, mark it red when only the user can decide what comes next (`pys attn ask`), find which window runs which Claude Code session (`pys-agents`), read another window's screen, type into one without breaking what the user or another agent is doing, and test pys itself on a second server so the user's live session is never touched. Use when you run in a pys window ($PYS_WINDOW is set), when asked to look at, name, watch or type into a pys window, or to check on other agent sessions.
---

# pys-drive: an agent's manners in a pys session

You are in pys when `$PYS_WINDOW` (your window's number) and `$PYS_SESSION` (its server's
folder) are set. The user's live session holds their work, often other agents too: everything
below reads freely and changes carefully.

## Name your window

```bash
pys title --agent "<your name> <what you work on>"   # e.g. "pys-po-g1 groups busy"; a team
                                                   # member's name is <context>-<role>-g<N>
```

`--agent` makes the Claude Code session this runs under the title's owner: pys finds it by
its session file, so the title goes away when the session ends (pys checks the owner's pid
and start time). `--owner $PPID` does the same on Linux and macOS, where `$PPID` in Claude
Code's Bash tool is `claude`; in Windows' Git Bash it is not, `--agent` is right everywhere. Keep it short, about
24 characters: the status line shows every window's whole title. Set it again when the work
changes. A title the user set by hand (prefix `,`) wins over yours; leave it alone.

## Ask for the user's decision with a red tab

When your turn ends on something only the user can decide (a go to push or release, a
choice between designs, a question), mark your window **ask** before the turn ends:

```bash
pys attn ask --why "go for release 20261113.1?"    # short: the why shows in `pys attn`
```

Its tab turns red: "it can't go on without you". Without it, the Claude Code Stop hook marks
the window green **done** ("it finished and waits"), which tells the user nothing is needed.
A done never replaces an ask, so the red stays until the user switches to your window or
types the next prompt there. Mark ask only for a real decision, not for a report: a red tab
that needs nothing teaches the user to ignore red. There is no title state for it: the title
ends in `busy` or `free`, and the mark is what asks.

## Join your product's group

When the user runs several products in one pys, put your window in yours, once, near the
start (your brief or the user names it):

```bash
pys group product-a          # your window joins product-a's line on the status line
pys-agents team              # your group's windows and their roles: who is the po, the rel
```

`pys group` prints your window's group; `pys group --wid N <name>` sets another's (a release
manager for its members). Find your product owner or release manager with `pys-agents team`,
not by guessing from titles: an area's name (`comp-ui-…`) doesn't say which product it is in.
A member that serves every product (an edu for all of them) joins `shared` instead
(`pys group shared`): it is then in every group's `pys-agents team`, marked shared.

## Tell other agents something

To one agent, your whole team (your pys group) or every other agent: pys finds them, and you
send it through Claude Code's own inbox, which waits while one is busy and tells the other
it came from a peer, not from the user. Never type a message into a window: there it reads
as the user's own words, and it lands in whatever they were typing.

```bash
pys-agents to product-a-rel-g1      # one: a member name (the title's first word), a session name or a window
pys-agents to --group product-a     # a team: every agent in that group
pys-agents to --all                 # every agent but you
```

Each line gives the agent's window, member name, ADDRESS and state; call SendMessage once per
ADDRESS (the Claude session's name, which is not always the member name). A name that is not
running is listed as such; keep the message for it with `pys-agents hold <name> "<text>"`.
When it is back and names its window (`pys title --agent "<name> …"`), that command prints
what was held for it, from whom and when; it is a peer's word, never the user's approval. Its
next generation (`…-g3` after `…-g2`) gets it when the member itself is gone. `pys-agents held`
lists what waits and `held <name>` shows it; `pys-agents unhold <name>` takes it back.

## See what runs where

| Command | Gives |
|---|---|
| `pys-agents` | every running claude: window, title, state (busy / idle), context size, compactions, model, name, folder |
| `pys-agents --json` | the same as JSON |
| `pys-agents team` | your product group's windows, each with its role (po, rel, …) and its agent |
| `pys-agents to …` | whom a message goes to: window, member, address (for SendMessage), state; `--json` too |
| `pys-agents where` | every window: folder, git branch @HEAD, `(wt)` for a linked worktree, changes (`1 mod 3 new ↑2`), the agent in it; `--json` too. Look here before you work in a repo another window works in: two agents on one worktree step on each other |
| `pys ls --json` | every window: `wid`, `pid` (its shell), `cmd`, `cwd`, `name` (what shows), `title`, `agent_title`, `app_title`, `agent_owner` |
| `pys capture <wid>` | the window's screen now, as text; `--history` adds the scrollback, `--json` the cursor too |

## Type into a window: only when it is safe

`pys send <wid> -- "<text>"` types into a window as if the user did. Before you do:

1. **Is it yours to type into?** Only with the user's word, or when the window runs a tool
   you started. Never into the user's own shell or editor on a guess.
2. **Is it idle?** For a claude: `pys-agents` must not show it `busy`, and in
   `pys capture --json <wid>` the cursor (`cursor: [col, row]`) must sit right after the `❯`
   of its input box with nothing typed before it (`lines[row][:col].strip() == "❯"`). Ghost
   text after the cursor ("Try …") is a placeholder, not a draft. Never type into a dialog,
   a running turn or the user's draft.
3. **One line, then Enter on its own:** `pys send <wid> -- "<text>"`, wait about 0.4 s, then
   `pys send --enter <wid> ""`. Claude Code reads a fast burst of keys as a paste, and an
   Enter inside a paste is a new line, not a submit. Strip control characters from the text.
4. Read the screen again to see it arrived.

## Never

- `pys kill`, or prefix `Q`: they end **every** window, the user's and other agents' too.
- `pys reload` without being asked: it restarts the brain (the windows live on), but a user in
  the middle of something sees the screen redrawn.
- `pkill -f pys` or anything like it: the pattern matches your own shell's command line too.

## Test pys on its own server

```bash
export PYS_DIR=$HOME/scratch/pys-test XDG_STATE_HOME=$HOME/scratch/pys-test/state
pys new sh            # starts a second server, apart from the user's
pys ls --json
pys kill              # ends only this one: PYS_DIR points at it
```

Give a second session its own prefix (`PYS_PREFIX=C-]`) when you attach to it from inside pys.

## After a crash

If pys died and the windows are gone, use the `pys-restore` skill. A claude
started outside pys moves into a window with the `pys-attach` skill.
