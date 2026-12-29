# py-screen

**A terminal multiplexer in Python, in the family of GNU screen and tmux:** windows and
splits that keep running when you detach, and a server you can restart, with new code or a
new config, without losing a single shell.

**1. Restart it, flood it: nothing is lost.** A window floods two million lines, a split
runs a clock, and `pys reload` restarts pys's brain while the clock keeps ticking:

![A window floods two million lines, a split runs a clock, the window list opens, and `pys reload` restarts the brain while the clock keeps ticking](https://raw.githubusercontent.com/congzhangzh/py-screen/main/docs/demo.v2.gif)

**2. Your agents come back.** `pys-agents` shows which window runs which Claude Code
session, and after `pys kill` (or a crash) `pys-sessions restore` opens them all again, each
with its session and folder ([For AI agents](#for-ai-agents)):

![Two agents in pys windows; pys-agents lists them; pys kill ends everything; pys-sessions restore opens both again, each with its session and folder](https://raw.githubusercontent.com/congzhangzh/py-screen/main/docs/demo-agents.v3.gif)

**3. Many agent teams, one screen.** Each window joins its product's group (`pys group
product-a`); once one row no longer holds the tabs, each product gets a line of its own,
a teacher for every product sits in `shared`, and `pys-agents team` tells a member who is in
its team and in which window ([Product groups](#product-groups)):

![Agents of two products join their groups; the status line gives each product a line of its own, the shared teacher a line with the windows in no group; pys-agents team lists product-b's team with roles; pys group --list](https://raw.githubusercontent.com/congzhangzh/py-screen/main/docs/demo-teams.v1.gif)

**4. Change it without a config file.** Prefix `o`, or a click on ` pys `, opens the
settings: here the product lines go off and on, the status rows step `− 1 +` to 3, and the
caption line under a window goes away; each change applies at once and is kept
([Settings](#settings)):

![The settings panel: product groups off (the plain flow of tabs) and on again, the status rows stepped down to 1 and up to 3, the caption line turned off; every file pys uses is listed with a check mark](https://raw.githubusercontent.com/congzhangzh/py-screen/main/docs/demo-settings.v2.gif)

A terminal workspace of my own, in Python: not a clone of screen or tmux, built for fun,
made more powerful and improved by daily use. The design is in [`spec/`](https://github.com/congzhangzh/py-screen/tree/main/spec/); the
current version is [`spec/spec.v3.md`](https://github.com/congzhangzh/py-screen/blob/main/spec/spec.v3.md).

```bash
uvx --python 3.14 py-screen              # try it: no install (the command is py-screen or pys)
uv tool install --python 3.14 py-screen  # the command is pys; uv fetches Python 3.14 if needed
pys                               # attach, starting the server on first use
```

No uv or Python? Each [release](https://github.com/congzhangzh/py-screen/releases) has a
ready-to-use bundle per system, with its own Python inside: unpack it and run `bin/pys`.

## Why py-screen

- **Restart without losing anything.** A tiny *keeper* owns every pty; the *brain* (screens,
  keys, rendering) is a separate process. `pys reload` (or `C-a R`) starts a new brain with
  new code or config, and your shells, editors and builds never notice.
- **Nothing is dropped under a flood.** Every byte a window writes is parsed, in order,
  shown or hidden, with backpressure instead of dropping. Apps that redraw by diff, such as
  AI coding agents, stay correct. With its libvterm engine, `seq 1 5000000` takes 1.6 s
  against GNU screen's 13.4 s.
- **Made to be driven by scripts and agents.** `pys ls --json`, `pys send`, `pys capture`
  and `pys title` (a window names itself, and a rename by hand still wins) make every window
  readable and writable from outside. An app's OSC 52 copy reaches your clipboard.
  For Claude Code there is more: `pys-agents` shows which window runs which session, and
  `pys-sessions` brings them all back after pys died (see [For AI agents](#for-ai-agents)).
- **Many agent teams on one screen.** `pys group` puts each window in its product's group;
  the status line gives each product a line of its own when one row no longer holds them,
  `shared` holds the windows that serve every product, and `pys-agents team` lists a
  member's team with each one's role and window. A tab turns red when its agent asks you
  something and green when its turn ends.
- **Friendly to the mouse and to newcomers.** Click a tab, the `+ ▾ ?` buttons (new window,
  the window list, the help), drag a separator; the settings panel (prefix `o`, or a click on
  ` pys `) changes the status line, the groups, the captions and the mouse at once, with no
  file to edit, and lists every file pys uses.
- **Configured in Python.** `~/.config/pys/config.py` adds status widgets and key bindings
  (`pys sample-config` prints a starting point).
- **Linux, macOS and Windows** (ConPTY), with wheels for six systems, each one tested on
  its own system before a release.

## Quick start

| Do | Keys (prefix `C-a`) |
|---|---|
| new window / split side by side / split stacked | `c` / `\|` / `-` |
| next / previous / pick from a list | `n` / `p` / `w` |
| scroll back | mouse wheel, or `Shift-PgUp` |
| copy mode | `[` (search with `/`, select with `v`, copy with `y`) |
| detach, then attach again | `d`, then `pys` |
| every key | `?` |

**Status:** milestone M1, used every day by its author on Linux; macOS and Windows are
tested on CI. It is young: tmux and GNU screen do much more (sessions by name, a huge set
of options). See [Known gaps](#known-gaps-m1).

## Use

```bash
uv tool install -e .       # puts `pys` in ~/.local/bin, running this checkout (edits apply on reload)
pys                        # attach (starts the server on first use)
pys ls [--json]     # windows
pys new [--select] [-- cmd …]
pys new --env BUDDY_LONG=1 -- claude --resume <id>   # K=V for that window's process only
pys send 0 'make test' --enter
pys capture 0       # the window's screen as text
pys title 'release · kit · #12 libfuse'   # name the window this runs in ($PYS_WINDOW)
pys title --wid 3 --clear                 # or another one; no text: print it
pys title --owner $PPID 'review · pys'    # dropped when that process ends
pys attn ask --why 'needs a password'     # mark this window: it wants you (red tab)
pys attn done --wid 3                     # its work is done, it waits (green); --clear
pys status voice playing --owner $$       # a speaker on this window's tab, while $$ runs
pys attach --guest  # a second screen (a phone, a web terminal): see "Several clients"
pys reload          # new brain, same shells
pys kill            # end everything
```

A window shows the first title that is set, in this order: one set by hand (prefix `,`, or
a `BIND` entry, saved with the layout), then one set by a program with `pys title` (also
kept across a reload), then the app's own (OSC 0/2), then the command's name. So an agent
can name its window, the app's spinner titles don't cover it, and a rename by hand still
wins; renaming to nothing shows the agent's title again. `pys ls --json` gives all three
per window (`title`, `agent_title`, `app_title`) next to the `name` it shows. A `pys
title` is one line of printable text, at most 200 characters.

An agent title outlives the agent that set it unless it names an owner: with `--owner PID`
the brain drops the title once that process is gone (checked every 2 s; on Linux by the
process's start time too, so a reused PID doesn't count). In Claude Code's Bash tool
`$PPID` is `claude`, so `--owner $PPID` ties the title to the session. Without `--owner`
it stays until cleared or the window closes. The owner is a PID as the brain sees it, so
it means nothing from inside a PID namespace (a sandbox with its own PIDs).

**A window that wants you** gets a mark on its tab, so you see it from any other window:
`7!` on red, **ask**: it can't go on without you (a permission prompt, a question); `7!` on
green, **done**: it finished and waits. Its app marks it ask by itself with a bell (BEL)
or a notification (OSC 9, as iTerm2 takes it; OSC 777;notify, as urxvt, VTE and Ghostty
do; OSC 9 followed by a number is ConEmu's progress bar or folder, so it isn't one); a
program or a hook marks it with `pys attn`. Switching to the window clears the mark (you
saw it), and the window in front of you is never marked. While an agent that marks its window through a hook
runs there, only its marks count, not its bell or notifications (Claude Code sends one a
minute after each turn). A done never replaces an ask: an
agent that ends its turn on a question marks itself `pys attn ask --why "…"`, and its
Stop hook's done right after leaves the red in place until you look or answer. Prefix `!` goes to the next
marked window, ask ones first. A marked window whose whole tab doesn't fit on the status
line still shows, as a short `7!`; the window list marks it too. `pys ls --json` gives
`attn`, `attn_why` and `attn_at` per window. For Claude Code, `pys setup` adds the hooks
that do it (below).

**What a window is doing now** shows as a sign after its number, as a browser marks the tab
that plays sound: `7 🔊 build`, its voice is playing; `7 🔇 build`, it is muted. A program
sets it with `pys status voice playing|muted` and takes it off with `--clear`; with `--owner
PID` it goes when that process ends. Click the sign to mute or unmute that window, without
leaving the one you are in; prefix `v` goes to the window that is speaking. A tab too long for
the line still shows its sign (`7 🔊`). Samvada, the voice, does all this by itself. A click
runs one of a few commands pys knows (`samvada --session mute` or `unmute`): a program only
passes its session's name (`--id`), never a command. Other kinds of status are kept and
listed (`status` in `pys ls --json`), with no sign yet.

**Your terminal sees them too.** A notification goes on to the terminal you attached from as
OSC 777;notify, its title the window's (`build: done`), unless that window is the one in front
of you there; and the windows' progress bars (OSC 9;4, ConEmu's, which installers, build tools
and agents may write) become one: the window in front's when it has one, else the most urgent
(error, then paused, then running, then busy), cleared when none is left or you detach. So
Ghostty's tab dot and progress bar, a toast, Windows Terminal's taskbar progress show what an
agent in any pys window does; a terminal without them ignores both. `FORWARD_NOTIFY = False`
keeps them in pys. `pys ls --json` gives each window's `progress`, `[state, percent]`.

**A program can have your terminal speak**, where you allow it. It prints a voice message,
`ESC ] 729 ; l=en:i=<id> ; <the text in base64> ESC \`, and the terminal at your end says the
sentence, also over ssh. That terminal must know the message; most don't yet, and ignore it.
pys speaks nothing itself: it takes the message out of the window's output and passes it on, from
windows in the back too, to one terminal, the one you typed in last.

- **Off until you allow it**, since any file or web page a window shows could hold such a
  message: `pys voice allow` for the window it runs in (or `--wid 7`), `pys voice deny` to stop,
  `pys voice` to see which it is. `VOICE = True` in the config allows every window you don't deny.
- **The answer** (`r=1` or `a=?` in the message asks for one: was it accepted?) goes only to the
  window that asked, and is not typed into an AI agent pys sees there; an agent beyond an `ssh`
  it can't see. A window that isn't allowed hears `off`. `pys ls --json` has the last question and
  its answer, as `voice`.
- One message is at most 640 bytes (longer text goes in pieces, `m=1` on all but the last), 32 a
  second per window. On Windows it is untested.

Keys: the prefix is **`C-a`**, or **`C-]`** when you run `pys` inside GNU screen (`$STY`
set), so the two don't fight. Override with `PREFIX` in the config or `PYS_PREFIX`.

| Keys | Action |
|---|---|
| `c` / `C-c` | new window in the focused window's directory |
| `\|` / `-` | split side by side / stacked, with a new window in the same dir |
| `\` / `_` | empty split side by side / stacked |
| `h` `j` `k` `l` | move the focus between panes |
| `r` then `h/l/j/k`, `=` | resize mode (any other key ends it) · `=` equalise panes |
| `x` / `X` | close the pane (window keeps running) / kill the window |
| `n` `p` `0`–`9`, `Alt-0`–`Alt-9` | next, previous, select |
| `!` | the next window that wants you (red first, then green) |
| `v` | the window whose voice is playing |
| `Space` or the prefix twice | toggle to the last window |
| `w` `"` `F2` | window list (`j/k`, arrows, digits, Enter, Esc) |
| `,` | rename the window |
| `S` | hide / show the widgets on the right of the status line, so the window tabs get the whole line (kept across a reload; `SHOW_WIDGETS = False` in the config starts hidden) |
| `g` | hide / show the group lines (see [Product groups](#product-groups)) |
| `W` | watch, read only, what another program runs (see [Watching](#watching-read-only)) |
| `?` | help: the windows (a digit or a click selects one), these keys, your config's bindings; Space pages when it does not fit |
| `o` | settings (also a click on ` pys `): see below |
| `a` | send a literal prefix |
| `d` · `C-l` · `R` · `Q` | detach · redraw · reload the brain · quit everything |

**A Ctrl-D too many.** Ctrl-D in another terminal tab ends its program, its shell and then the
tab, and your terminal shows the next tab: if that is pys, one press too many (or a key held
down) used to end the agent in front of you. pys asks the terminal to report when it gets the
focus and drops a Ctrl-D that comes within a second of that; the status line says so, and
pressing it again works as always. (The terminal must report its focus, as most do.)

Without the prefix: `Alt-0`…`Alt-9` select, `F2` opens the list, **`Alt-Tab` /
`Alt-Shift-Tab`** go to the next / previous window. Desktops usually keep Alt-Tab for
themselves (GNOME: `org.gnome.desktop.wm.keybindings switch-applications`), so it reaches
py-screen only where the desktop lets it through, e.g. over ssh from another machine.
Inside GNU screen, screen's own `bindkey` lines may also take the Alt keys first.

### Mouse

On by default, like tmux's `mouse on`:

| Mouse | Does |
|-------|------|
| click a pane | focus it; its app gets the click too if it asked for the mouse |
| click a window in the status line | select it |
| middle-click a window in the status line | kill it (as prefix `X` does for the one in front), as a browser closes a tab |
| click the `+` after ` pys ` | open a new window in the folder of the one in front (as prefix `c`); shown only while the mouse is on |
| click the `▾` after the `+` | the window list (as prefix `"`); a `✕` ends each row: click it once and it asks `close? ✕`, click again and that window closes, the list stays open; any other click or key cancels |
| click the `?` after the `▾` | this help (as prefix `?`): every key, your bindings, the mouse; a click on a window in it selects that window |
| click `⊟` / `⊞` before the `?` (with `ADVANCED = True`) | hide the group lines / bring them back (as prefix `g`) |
| click `◉` (with `ADVANCED = True` and a `WATCH`) | the watch list (as prefix `W`) |
| drag a `│` separator or a caption line | resize the panes on both sides |
| wheel, touch drag | goes to the pane under the pointer, focused or not: an app that asked for the mouse gets it; a full-screen app that didn't (less, man) gets arrow keys; anything else (a shell, Claude Code) scrolls back through its history (see Scrollback) |
| Shift+drag | select text in your terminal (most terminals; the mouse is pys's otherwise) |

Every report is routed to the pane under the pointer and rewritten in that pane's
coordinates, in the encoding the app asked for (SGR 1006, or the old X10 form). A press
grabs its pane: the drag and the release go there even if the pointer leaves it.
`MOUSE = False` in the config gives plain drags back to the terminal; the mouse is then
pys's only while the focused app asks for it (still translated per pane).

### Scrollback

Each window keeps the rows that scroll off the top of its screen (`SCROLLBACK`, 5000 by
default; the alternate screen of full-screen apps keeps none, as in xterm). The wheel or a
touch drag (a phone's terminal sends it as wheel reports), or Shift-PgUp / Shift-PgDn,
scroll the pane back and forth through them; the caption shows `[rows back/rows kept]`.
The view is only a view: the app keeps running and drawing (Claude Code's input box
included), and output that arrives meanwhile doesn't move the rows you are reading. Any
key that goes to the app takes the pane back to live. `ESC [ 3 J` (what `clear` sends)
empties the history. `pys capture --history` prints it.

### Copy mode

Prefix `[` (or prefix `Esc`) puts a cursor on the focused pane, over its history and
screen, as GNU screen and tmux do; the caption says `[copy back/kept]` and the status line
lists the keys. The pane is frozen as it was at the start, as in tmux: the app keeps
running and its output is kept, but it shows only when copy mode ends, so an app that
redraws in place (a spinner, `top`, Claude Code's fullscreen mode) doesn't change the text
under the cursor. An app on the alternate screen (`alt` in `pys ls --json`) keeps no
history in pys: copy mode reaches only its one screen, and its own history is the app's
to scroll (Claude Code: PgUp / PgDn, the wheel).

| Keys | Do |
|------|----|
| `h j k l`, arrows, wheel | move (the view follows the cursor) |
| `0 ^ $`, `w b` | line start / first word / end, next / previous word |
| `C-u C-d`, `C-b C-f`, `PgUp PgDn` | half a page, a page |
| `g G` | the oldest row, the newest row |
| `/ ?`, `n N` | search down / up (lower case matches any case), again the same / other way; the match is marked yellow |
| `v` or `Space` | start or drop a selection |
| `y` or `Enter` | copy the selection (without one, the cursor's row) and leave |
| `Esc`, `q`, prefix | drop the selection; leave |

A copy is kept for prefix `]`, which types it into the focused window (as a bracketed
paste when the app asked for one), and is sent to your terminal as OSC 52, which puts it
on the system clipboard in terminals that allow it (kitty, ghostty, WezTerm, iTerm2,
Windows Terminal, foot; not GNOME Terminal, and not through a GNU screen or tmux around
pys). It goes through ssh too, since it is only bytes on the way to your terminal.

An app can copy the same way: an OSC 52 from any window, shown or not, is treated as a
copy, so what Claude Code or vim (over ssh, with a plugin) copies gets to the terminal
you are attached from. An app can't read the clipboard: pys doesn't answer the OSC 52
query. A copy over about 750 KB is dropped whole. `Shift+drag` is another path: your
terminal selects by itself and pys never sees it, so copy with your terminal's own key.

`pys ls --json` says per window whether it is in copy mode, how far it is
scrolled, how much history it keeps, and which mouse mode (`1000`/`1002`/`1003`, `0` =
none) and screen (`alt`) its app asked for: an app with a mouse mode gets the wheel itself.

A row costs about 36 bytes per cell up to its last visible one: a window full of
100-column lines holds ~18 MB at 5000 rows. Keeping rows has a price on floods too: about
0.2 µs a line (see `bench/README.md`).

### Product groups

When one pys holds the windows of several products (each with its own team: a product
owner, a release manager, the members for its parts), `pys group <name>` puts a window in
its product's group, from inside it, or `pys group --wid 7 product-a` from anywhere.
`pys group` prints a window's group, `--list` every group and its windows, `--clear` takes
a window out. The group is the window's, kept across a reload and by `pys-sessions`.
A window opened from another (prefix `c`, `+`, a split, `pys new` typed in it) joins its
group, so a member a release manager starts lands in its product; `pys new --group G`
picks one (`""` for none). An agent that starts in a window in no group is told to join
its product's (the pys rule and the SessionStart hook).

The status line shows the groups together. While one row holds every tab, that row has
each group led by its name, and the windows in no group led by `others`; when it doesn't,
each product gets its own line, more rows of its own when its tabs need them (indented
under its name), then a line `others` for the windows in no group, and pys's own row comes
last, with no window on it: the buttons, the motto and its maker, the widgets:

```
 product-a  0* product-a-rel-g1 #373 busy  1 product-a-comp-g3 #369 busy  3 product-a-dbg-g1 busy  4 product-a-comp-g4 free  6 product-a-po-g3 #374 free
            7 product-a-rev-g3 free  8 product-a-comp-g1 #374 busy
 product-b  2 product-b-po-g8 free  9 product-b-comp-g1 free
 shared     5 all-edu-g1 free  others│ 10 pys-po-g1 groups busy
 pys  +  ▾  ?             many agent teams, one Brahman · by CZ, an engineer for engineers, near the magnet             15.81  11-14 03:52
```

A window that serves every product, such as one edu for all of them, goes in the group
`shared` (`pys group --wid 5 shared`). It shares a line with the windows in no group, first,
then `others│`; it is drawn once, not under every group, and `pys-agents team` lists it in
every group's team, marked shared.

Each piece of pys's row can go: `BUTTONS = False`, `SLOGAN = False`, `SHOW_WIDGETS = False`
(or their rows in the settings). `GROUPS = False` turns the product lines off, for one who
doesn't use groups or wants the rows: the plain flow of tabs, as without groups; each
window keeps its group, so `pys-agents team` still works.

**Hidden, one tap away.** On a phone the lines of many groups can take most of the screen. Prefix
`g` hides them, and so does the `⊟` before the `?` once `ADVANCED = True` (a row in the
settings; turning it off there brings them back). One row stays: the window in front, those
you'd miss (red, a voice, green; `+4` counts what doesn't fit and opens the window list) and
the widgets. Prefix `g`, or `⊞` with `ADVANCED = True`, brings them back. A small terminal
(under 80 columns or 24 rows) and a large one each keep their own choice, also across a
reload, so hiding them on the phone leaves the desktop as it is.

```
 pys  +  ▾  ⊞  ?  7* product-b-po-g8 free  3!  6!  +4
```

It grows as soon as a tab would not fit whole and goes back only when a window opens or
ends or the terminal is resized, like the status line's rows. `pys-agents team` lists the
windows of your own group with their roles (the first word of a title before a `-`:
`po-…`, `rel-…`), so a member finds its product owner; `pys-agents --group` and
`pys-agents where --group` keep to one group. The window list (`F2`) has a Group column.

### Watching, read only

Some programs run agents or jobs out of sight, with no terminal: a chat bot that starts them, a
scheduler. `WATCH` names such programs; prefix `W` (or `◉`) lists what they run now, and Enter
or a click shows one in a window of its own, in a group named like its program:

```python
WATCH = {"jobs": ["my-jobs", "watch"]}   # a name (at most 16 characters): the command
```

The command answers two things, and pys asks it for nothing else:

| pys runs | It prints |
|---|---|
| `my-jobs watch list` | a JSON object per line: `{"id": "7", "name": "nightly tests", "state": "running"}` |
| `my-jobs watch show 7` | what run 7 has written, then what it writes, until it ends: plain text, colours allowed |

**Read only is enforced, not promised.** Keys, clicks, a paste and `pys send` stop at pys (the
status line says so); `show` has `/dev/null` as its input and no terminal to read from; and of
what it prints only text and colours reach the window: no clipboard, title or notification.
Closing the window (prefix `X`) ends the viewer, never the run. Who can watch: whoever can
attach to your pys, a guest too, so a program lists nothing you would not show them.

### Several clients

Attach from as many terminals as you like. Each client has its own view: its own current
window and splits, so prefix `n` in one never moves another; a new client starts from the
view of the one used last, and a command from outside (`pys select`, `pys new`) acts in
that one's view. A window can have one size only: it takes the size of its pane in the
client used last that shows it, as tmux's `window-size latest`, and another client that
shows it sees it cropped (the rows around its cursor, so a prompt stays in sight).

`pys attach --guest` is for a second screen, such as a phone or a web terminal: a guest
never resizes a window a normal client shows, so your desktop never shrinks to a phone's
size. A window only a guest shows takes the guest's size, and gets its home size (the last
a normal client gave it) back as soon as no guest shows it any more, shown or not.
`pys ls --json` lists each client's view (`client_views`) and each window's size.

### Settings

Prefix `o`, or a click on ` pys `, opens the settings: the buttons (`BUTTONS`), the status
rows the tabs may take (`STATUS_LINES`), the widgets (`SHOW_WIDGETS`), the mouse
(`MOUSE`), the motto (`SLOGAN`), the product lines (`GROUPS`) and the caption line under a
window (`CAPTIONS`) and what goes on to your terminal's tab (`FORWARD_NOTIFY`), how often output is drawn while you don't type (`OUTPUT_FPS`), and the daily look for a new version (`UPDATE_CHECK`), each with its value and where it comes from (default, config.py, set here). A
click or Enter on a row changes it at once (the next value, round to the first); the status
rows, 1 to 5, are a stepper, `− 2 +`: a click on `−` or `+`, `←` `→`, `-` `+` or a digit sets them
(more than 5 in `config.py`, if you want). It keeps what you set in
`~/.config/pys/config.d/50-settings.py`, a file the panel writes whole; your `config.py` is
never touched, and as config.d runs after it, a value set here wins. Below, **Files pys
uses**: your config and its drop-ins, the skills linked into Claude Code and where they point,
the pys hooks in Claude Code's `settings.json`, this pys's code and the Python that runs it;
`✓` there, `⚠` another install's, `✗` missing (`pys setup` adds it). The title bar of the
settings and of the help says which pys this is, `20261113.3 · 1a2b3c4` (a checkout says
`dev` and its commit), its motto and who made it: *many agent teams, one Brahman · by CZ, an
engineer for engineers, near the magnet*. The motto alone sits dim
in the status line's blank space between the tabs and the widgets, only when it fits whole;
the tabs take that room first (`SLOGAN = False`, or the panel, turns it off).

### Config

`~/.config/pys/config.py` (plain Python, read on every brain start, so `C-a R` applies an
edit): status widgets, the caption line, extra key bindings. See `src/py_screen/config.py` for
the helpers.

```
pys doctor                 # where it is, and a check: it loads it as the brain does, runs each
                           # widget and the CAPTION once (text, time, error), and finds typos
                           # (WIDGET for WIDGETS: pys never reads it), an ON_CHANGE not on PATH
pys doctor --init          # write the sample there; never over yours
pys doctor --reset         # keep yours as config.py.<YYYYMMDD-HHMMSS>, then write the sample
```

**Drop-ins:** `~/.config/pys/config.d/*.py` run after `config.py`, in name order, in the same
namespace: a file there sets a name (`PREFIX = "C-b"`) or changes what came before
(`WIDGETS.append(...)`, `BIND["x"] = ...`), so a machine's own lines, or a tool's, live apart
from the config you share or replace. `pys setup` writes its ON_CHANGE to
`config.d/50-pys-setup.py` and never edits `config.py`. A drop-in that fails is named by
`pys doctor` (with its line) and left out; the others still count. Next to a `$PYS_CONFIG` of
another name, the folder is `<its name>.d`.

**The caption line** (the line under each pane: its number and name, then its folder) takes
`CAPTION` in place of the folder: any object with `.every` and `async update(ctx) -> str`, run
for each window on screen (`ctx`: `cwd`, `wid`, `pid`), at most 5 s per update.
`caption()` from `py_screen.agents.widget` shows where the work is: the folder and its git
branch and changes, and for a window with an agent in it, the folder it started in first, then
the repo it last wrote in (✎) when that is elsewhere:

```python
from py_screen.agents.widget import caption
CAPTION = caption()        # " 3 build fix  ~/src/app ✎ ~/src/app-fix  fix-build wt 1 mod "
```

It reads: started in `~/src/app` (its Bash goes back there, and a resume runs there), works in
`~/src/app-fix` (✎), on branch `fix-build`, a linked worktree (`wt`), 1 tracked file
modified. Also: `3 new` untracked files, `↑2 ↓5` commits ahead of / behind the upstream (as of
the last fetch), `@1f0e2c1` a detached HEAD; nothing after the branch: clean.

```python
WIDGETS = [cmd(["git", "-C", "{cwd}", "branch", "--show-current"], every=10), load(), clock()]
BIND = {"T": ("top", ["htop"])}   # C-a T opens a window running htop
MOUSE = True                      # False: plain drags select text in the terminal
SCROLLBACK = 5000                 # rows of history per window; 0 = none
OUTPUT_FPS = 3                    # how often a second what programs print by themselves is
                                  # drawn (after a key or a click: at once); 60 = always at once
VOICE = False                     # True: programs in any window may have your terminal speak
UPDATE_CHECK = False              # True: ask PyPI once a day for a newer pys (⇡ says there is one)
STATUS_LINES = 2                  # rows the window tabs may take; 1 = one row, as before
                                  # (the settings offer 1 to 5; any number works here)
BUTTONS = True                    # + ▾ ? after " pys "; False gives their room to the tabs
SLOGAN = True                     # the motto, dim, in the status line's blank space
GROUPS = True                     # product groups on lines of their own; False: the plain flow
ADVANCED = False                  # True: ⊟ hides the group lines (prefix g), ◉ watches (prefix W)
WATCH = {"jobs": ["my-jobs", "watch"]}   # programs whose runs you can watch, read only
CAPTIONS = True                   # the caption line under a window; False: none while it fills
                                  # the screen (its text takes the row), a split keeps them
FORWARD_NOTIFY = True             # notifications and progress go on to your terminal's tab
```

**The status line grows a row when the tabs don't fit** (up to `STATUS_LINES`, 2 by
default). The tabs flow like text from its first row, after ` pys + ▾ ? `; the widgets stay at
the right of its last row, with the budget they always have (two thirds of a row at most).
It takes a row as soon as a tab would be left out, and gives it back only when a window
opens or ends or the terminal is resized, never because a title or a widget got shorter:
each change of its height resizes every pane, and each app redraws, so an agent title that
goes `busy` / `free` must not make the screen jump. When even `STATUS_LINES` rows are not
enough, the tabs that don't fit are left out as before (a window that wants you still shows
short, ` 7! `), and the window list (`F2`) has them all.

```
 0 sh  ~/projects/py-screen
 pys  +  ▾  ?  0* sh  1 sh  2 sh  3 sh  4 sh  5 sh  6 sh
 7 sh  8 sh  9 sh                         3.16  11-11 19:19
```

`pys sample-config` prints a fuller sample to start from (`pys sample-config >
~/.config/pys/config.py`): CPU, memory and network (down/up in kB/s) widgets and a clock
that ticks on each second, written in the config itself, and `branch()` from
`py_screen.agents.widget`: the focused window's git branch, worktree and changes, and for a
window with an agent in it, the repo the agent last wrote in (✎, see
[For AI agents](#for-ai-agents)). A widget is any object with `.every`, `.text` and
`async update(ctx) -> str`, so new ones need no change to pys; `ctx` is the focused window:
`cwd`, `wid` and `pid` (its process).
CPU, memory, network and disk (read/write in kB/s) read `/proc` on Linux; on macOS and
Windows they use psutil, which pys installs there.

The layout (splits, focus, renamed titles) is saved on every change, so a reload keeps it.

### What the windows were: ON_CHANGE and the server record

`pys kill` and prefix `Q` end every window and delete the layout. Two things keep what they
were, so a tool can bring them back:

- **`ON_CHANGE`** in the config, a command (an argv list), run about 2 s after a change (a
  window opens or exits, a title changes, the brain starts) with `PYS_EVENT=change`, and once
  before `pys kill` / `Q` with `PYS_EVENT=kill`, while every window still runs; the kill waits
  for it at most `KILL_HOOK_TIMEOUT` seconds (5), then ends as before. One run at a time
  (changes during a run give one more run after it); `PYS_DIR` is set, so `pys ls --json`
  inside it reaches this session; its output goes to `server.log`.
- **The server record**: on the same changes and at a kill, the brain writes
  `$XDG_STATE_HOME/pys/servers/<start YYYYMMDD-HHMMSS>-<server pid>.json` (default
  `~/.local/state`, a session with its own `PYS_DIR` too, since the runtime dir is gone at the
  next boot): the server's pid, `started`, `updated`, `ended` (set when it ends by a kill or
  `Q`, with the windows it ended; by its last window, with none; `null` while it runs or if
  it died), and each window's `wid`, `pid`,
  `cmd`, `cwd` (its shell's current directory), `name`, `title`, `agent_title`,
  `agent_owner`. One file per server life, rewritten whole (tmp + rename), never deleted.

```python
ON_CHANGE = ["pys-sessions", "save", "--quiet"]   # comes with pys (below), or a script of
                                                  # your own: an argv list
KILL_HOOK_TIMEOUT = 5
```

Sockets live in `$XDG_RUNTIME_DIR/pys/` (`PYS_DIR` overrides; keep it short: an AF_UNIX
path is limited to 108 bytes). Server log: `server.log` in that dir.

Each window gets `PYS_WINDOW` (its number) and `PYS_SESSION` (its server's dir). `pys`
typed in a window of the same session refuses to attach: the session would show inside
itself and the keys would loop between the window and the server. Another session
(`PYS_DIR=<dir> pys`) may be nested; give it its own prefix (`PYS_PREFIX`).

## For AI agents

Agents such as Claude Code often run in pys windows, several at a time. pys comes with two
commands for them and two skills that teach an agent to use pys well. They are built only on
the commands above, so the core knows nothing of them. Claude Code for now (Codex later);
Linux, macOS and Windows (processes: `/proc` on Linux, psutil elsewhere).

**All of it in one step**, the same for uvx, pip, a uv tool and the bundle:

```bash
pys setup          # what it would do
pys setup --yes    # do it; running it again is safe
```

1. a config: the sample when you have none, with `ON_CHANGE` snapshots on (`pys-sessions
   save`, below); a config of your own is kept, a copy first, and `ON_CHANGE` is added only
   when it has none;
2. the skills `pys-drive`, `pys-restore` and `pys-attach`, linked into Claude Code's `skills` folder;
3. a rule, `rules/pys.md` in Claude Code's folder: how to work in a pys window (name it,
   look before you type, never `pys kill`), a file you can read, loaded by every session (a
   skill is read only when a task calls for it). Running setup again brings it up to date;
   a `pys.md` that is not pys's is left as it is. While the rule is there, the hook below
   only adds the window's number;
4. a `SessionStart` hook in Claude Code's `settings.json` (a copy of it first): every claude
   that starts in a pys window is told, in a few lines, that it is in pys, which window, how
   to name it, how to look before it types, never to `pys kill`, and how to run pys from this
   install; outside pys it says nothing. `python -m py_screen.agents.instructions --show`
   prints the text. A skill is read when a task calls for it; these lines are always there.
5. hooks for `Notification`, `Stop`, `UserPromptSubmit` and `SessionEnd`
   (`python -m py_screen.agents.attn`): a claude's tab turns red when it asks you (a
   permission prompt), green when its turn ends, and back when you answer. Claude's idle
   reminder is left out: the turn's end marked it already, and once you looked it stays
   seen. Outside pys, or with no server, the hook does nothing and never holds Claude up.

![Two agents in pys windows; pys-agents lists them; pys kill ends everything; pys-sessions restore opens both again, each with its session and folder](https://raw.githubusercontent.com/congzhangzh/py-screen/main/docs/demo-agents.v3.gif)

(The agents in the demo are stand-ins that write what Claude Code writes; it is recorded in a
container with `docs/record-demo-agents.sh`.)

**`pys-agents`**: every running claude, the window it runs in, and how it is doing:

```
$ pys-agents
WIN  TITLE              STATE  CTX   COMPACT  MODEL     NAME      FOLDER
0    review PR 42       idle   237k  0        opus-5-5  reviewer  ~/src/app
2    build fix          busy   844k  1        opus-5-5  builder   ~/src/app
-    -                  idle   12k   0        opus-5-5  -         ~/notes
```

CTX is what the last call held (input, cache read and written, from the transcript), COMPACT
the compactions so far; a claude outside pys shows window `-`. `--json` gives one object per
claude (`window`, `pid`, `session`, `name`, `state`, `cwd`, `context_tokens`, `model`,
`compactions`, and `titled_by_it` when it named its window with `pys title --owner`).

**`pys-agents where`**: every window, agent or not, with the git state of its folder:

```
$ pys-agents where
WIN  TITLE         FOLDER              BRANCH                       STATE        AGENT
0    review PR 42  ~/src/app           main @a96cd56                clean ↑2     claude reviewer (idle)
1    build fix     ✎ ~/src/app-fix     fix-build @1f0e2c1 (wt)      1 mod 3 new  claude builder (busy)
2    -             ~/notes             -                            -            -
✎ = the repo of the agent's latest writes (its transcript), not the folder it started in
(wt) = a linked worktree (git worktree add) of that repo
```

An agent's folder is not where it works: Claude Code keeps the folder it was started in, its
tools take absolute paths anywhere, and its Bash shell goes back to the start folder after
every command. So for an agent, `where` looks at what it did: the files it last wrote (Write,
Edit) and the `cd <dir> && …` its Bash commands start with, newest first, and shows the first
one inside a git repo (✎). A Read is not work, and a folder outside any repo is skipped.
`--json` keeps both: `cwd` (where it started) and `works_in`.

STATE is `git status` against the upstream (↑ ahead, ↓ behind, as of the last fetch); git runs
with `--no-optional-locks`, so it never takes the index lock from under you. `--json` gives
`git: {repo, top, common, worktree, branch, head, changed, untracked, ahead, behind}` per
window.

**`pys-agents to`**: whom a message goes to, when one agent has news for another, for its
team or for every other agent:

```
$ pys-agents to --group product-a
WIN  MEMBER            ADDRESS           STATE
5    product-a-po-g1   product-a-07      idle
6    product-a-rel-g1  product-a-rel-g1  busy
send it with SendMessage to each ADDRESS: it waits while one is busy
```

A target is a member name (a title's first word), a Claude session name or a window, or
`--group G` (a team is a pys group), or `--all` (every agent but the sender). The sender's
own window is never in it. pys only finds them: the message goes through Claude Code's own
inbox, which waits for a busy session and marks it as a peer's. pys never types a message into
a window, where it would read as the user's words and land in what they were typing. For a
member that is not running, `pys-agents hold <name> "<text>"` keeps it (in
`~/.local/state/pys-mail/`, read messages kept beside it). The member gets it when it is back
and names its window with `pys title --agent "<name> …"`: that command prints each held
message with its sender (named by pys from the sender's window) and when. When the member
retired, its next generation gets it (`product-a-po-g2` what was held for `product-a-po-g1`),
marked as such. `pys-agents held` lists what waits, for whom and since when, `held <name>` shows
it, and `pys-agents unhold <name>` cancels it (kept in a file beside). `hold` says so when the
member runs now, or when the name is no member's and could wait for ever.

**`pys-agents attach`**: you started Claude Code in a plain terminal and want it in pys. Ask that
claude to "attach to pys" (the `pys-attach` skill), or run it yourself with its pid or name:

```
$ pys-agents attach
window 12 waits for this session. Type /exit in the claude's own terminal (or close it) and the session goes on in window 12; `pys attach` shows it.
```

A running program can't change its terminal, but its session can go on elsewhere: the window
waits until the old claude ended (two on one session would both write to it), then runs
`claude <its flags> --resume <id>` in its folder. pys never ends the old one itself, and
Ctrl-C in the window leaves it where it is.

**`pys-sessions`**: keep what every window is, and open it all again after pys died (a
kill, a crash, a reboot):

```python
# ~/.config/pys/config.py
ON_CHANGE = ["pys-sessions", "save", "--quiet"]   # a snapshot at each change and before a kill
SESSIONS_KEEP_ENV = []    # variables of a claude's environment its resume gets back
```

| Command | What it does |
|---|---|
| `pys-sessions save` | snapshot each window: folder, titles, git repo / branch / HEAD / worktree, the Claude Code session in it with the flags it was started with, the last 3000 lines of its screen; for an agent, also where it worked (`works_in`, as in `where`); only when something changed, or every 2 h |
| `pys-sessions list` / `show [SNAP]` | the snapshots, what one holds |
| `pys-sessions restore [SNAP] [--only W,W] [--yes]` | a dry run, then each window again: `claude <its flags> --resume <id>`, or a shell in its folder; title `↺<old title>` until the agent sets its own. The dry run says which branch each window was on, and when a worktree's folder is gone since, the `git worktree add` that brings it back |
| `pys-sessions forensic [--write]` | no snapshot of the dead server? rebuild it from its server record (folders, titles) and from what Claude Code leaves behind (sockets, transcripts), with a `why` per window |
| `pys-sessions install` | a systemd user timer running `save` every 2 minutes, besides ON_CHANGE (Linux; on macOS and Windows ON_CHANGE alone does it) |

Snapshots go to `~/.local/state/pys-sessions/<YYYYMMDD-HHMMSS>/` (`PYS_SESSIONS_DIR`) and are
never deleted or overwritten.

**Skills.** `pys-agents skills --install` links them into `~/.claude/skills` (one of the same
name that is already there is left alone; a link to a pys install that is gone is renewed; on
Windows, without the right to make a symlink, a directory junction). A link points into the
install that ran the command, so run it from one you keep (`uv tool install`, pip, a bundle):
a `uvx` run lives in uv's cache, which `uv cache clean` empties.

- `pys-drive`: name your window, find the other sessions, read a window, type into one only
  when it is idle (text, then Enter on its own: an Enter inside a paste is a new line), never
  `pys kill`, test pys on a second server.
- `pys-restore`: bring the windows back after pys died, step by step, showing the plan first.
- `pys-attach`: move a claude that was started outside pys into a window, with its conversation.

Both commands read Claude Code's own files (`~/.claude/sessions/<pid>.json`, the transcripts
under `~/.claude/projects/`; `CLAUDE_CONFIG_DIR` moves them). Those are not a documented
interface, so the reads are defensive: after a Claude Code update a field may show `-`
until pys catches up.

## How it works

```
client (pys attach) ──► brain (Python, restartable) ──► keeper (tiny, stable) ──► ptys
```

- **keeper** owns every pty and child process and is the only reader of their output
  (a byte pump with a ring buffer per window). It restarts the brain when it exits.
- **brain** holds a pyte screen per window, renders the current one plus a status line,
  handles keys and answers RPCs. `pys reload` restarts it; shells never notice, because
  the ptys live in the keeper. The new brain replays the ring buffers, then nudges each pty
  (SIGWINCH) so full-screen apps repaint.
- **client** puts the terminal in raw mode, forwards keys and size, prints frames, and
  reconnects by itself across a brain reload.

### Floods: the screen model is lossless

Every byte a window writes is parsed, in order, whether the window is shown or hidden,
attached or not. That matters most for apps that draw by diff, like Claude Code: they
write only the cells they think changed and never rewrite a cell they think is right, so
a single lost byte leaves wrong cells for good (and a lost mode switch, such as the
alternate screen or bracketed paste, breaks input too). Until 2026-11-01 py-screen parsed
only the tail of a flood and dropped a hidden window's output past 128 KB; that is what
left stray characters in Claude's status line.

Parsing is the slow part (pyte in Python; py-screen's fast paths for plain text, line
feeds and CSI sequences take it from 0.85 to 1.7 MB/s of scrolling text), so:

- **Backpressure, not dropping.** The keeper gives each window a **credit** of 256 KB
  un-acked output and stops reading that pty past it. The brain acks bytes only once it
  has parsed them, so a flooding app simply waits on its write, as under GNU screen. One
  window can't fill the shared stream, so another window's echo never waits behind it.
- **Small steps.** The brain parses in steps of 2 ms (2 KB per window per turn, shown
  windows first, the others round robin), then goes back to keys and frames.
- **Keys first.** For 100 ms after a key, only shown windows are parsed: nothing else
  stands between a key and its echo (about 2 ms median while a hidden window floods).

A flood runs at the parser's speed. With the vterm engine (libvterm, in C) that is faster
than GNU screen: `seq 1 5000000` takes 1.6 s against screen's 13.4 s, a 50 MB coloured log
0.9 s against 8.1 s ([`bench/README.md`](https://github.com/congzhangzh/py-screen/blob/main/bench/README.md) has the history).

**Screen engines.** Each window's screen is a `term.Term`; `PYS_TERM` picks the engine:

| Engine | What | When |
|---|---|---|
| `vterm` (default) | [libvterm](https://github.com/congzhangzh/py-screen/blob/main/deps/README.md)'s parser and state, compiled in, with py-screen's own screen store | When the C extension was built (needs a C compiler at install; release wheels have it) |
| `pyte` | [pyte](https://github.com/selectel/pyte) with pure-Python fast paths | Always there; about 20× slower on floods |

`PYS_TERM=vterm` makes a missing extension an error instead of a quiet fallback.

A sequence that pyte can't apply (an extra parameter, a `?` where none is defined, an
unknown erase value) is ignored, as terminals do; the bytes after it are still parsed.

## Releases

A tag is a release. Pushing a tag `<YYYYMMDD>.<N>` on a commit of `main` publishes that
version on [PyPI as `py-screen`](https://pypi.org/project/py-screen/) and as a
[GitHub release](https://github.com/congzhangzh/py-screen/releases), once, never replaced:

```bash
git tag 20261106.1 <sha> && git push origin 20261106.1
```

Every push, on every branch, and every pull request runs the same tests, in
[`ci.yml`](https://github.com/congzhangzh/py-screen/blob/main/.github/workflows/ci.yml), and
publishes nothing. A release runs them again, then builds, in
[`release.yml`](https://github.com/congzhangzh/py-screen/blob/main/.github/workflows/release.yml),
and must pass:

- the suite on Linux and macOS, and the RPC smoke test on Windows, on both screen engines
  (vterm and pyte);
- the vterm engine built with ASan + UBSan and fuzzed against libvterm's own screen
  (a long run every night, in [`sanitize.yml`](https://github.com/congzhangzh/py-screen/blob/main/.github/workflows/sanitize.yml));
- a parse-speed check: vterm's lead over pyte must keep at least half of the newest
  recorded run's (`release/bench_gate.py`, against `bench/results/parse-*.json`);
- each wheel, built by cibuildwheel from the sdist, installed and smoke-tested on the vterm
  engine on its own system: Linux x86_64 and aarch64 (manylinux), macOS arm64 and x86_64,
  Windows x86_64 and ARM64; the Linux riscv64 wheel is built and smoke-tested under
  emulation (QEMU);
- a ready-to-use bundle per system (below), built from that wheel, unpacked into another
  folder and smoke-tested there with no uv or Python on `PATH` (none for riscv64 yet).

GitHub sometimes has no Mac to give. A release then goes out without it, says in its notes what
is missing, and the next one brings it (`release/gate.py`); a test that ran and failed always
stops the release. On riscv64, installing needs a C compiler: psutil has no wheel for it.

Install with [uv](https://docs.astral.sh/uv/), which fetches Python 3.14 if needed and picks
the wheel for your system:

```bash
uv tool install --python 3.14 py-screen   # the command is pys
```

**Updating:** `pys update` shows the installed and the newest version and what is new, and asks
(`--check` only looks, `--yes` doesn't ask, `--back` returns to the version before). Your windows
and what runs in them stay; prefix `R` loads the new code. On a yes it first checks the new
package's signature: built by this repository's release workflow, from this repository, and
unchanged since; then uv installs it, and pys compares what was installed with what it checked. If
anything doesn't fit, nothing changes, or the old version goes back in place. That proves who
built it, not that it is free of mistakes, and it doesn't cover the two small packages pys needs
(pyte, wcwidth). It replaces only a pys that `uv tool install` put there, on Linux and macOS; for
any other (pip, a bundle, a source folder, Windows) it says what to run. By hand:
`uv tool install --python 3.14 py-screen@latest`.

**Looking by itself is off.** Turn it on in the settings (prefix `o`), or with
`UPDATE_CHECK = True`: once a day pys asks PyPI for the list of versions, and a small `⇡` before
the `?` says there is a newer one; a click opens `pys update`, which asks. While it is off, pys
contacts nobody. PyPI (and GitHub, for the lines on what is new) see what any web server sees,
your internet address; pys sends nothing about you or your machine.

**What pys keeps on your machine:** `pys files` lists every file and folder it uses, and what each
is.

The import is `py_screen` and the command `pys`. Until 20261109.2 the package was
`py-screen-mux` (an older `pyscreen` held the name); that name is no longer on PyPI, so
`uv tool upgrade py-screen-mux` finds nothing. To move to the new name:
`uv tool uninstall py-screen-mux && uv tool install py-screen`, then `pys setup --yes` (it
points the skills and the hook at the new install).

Or take the **ready-to-use bundle** for your system from the
[release](https://github.com/congzhangzh/py-screen/releases): `pys-<version>-<os>-<arch>.tar.gz`
(`.zip` on Windows) holds its own Python 3.14, pys and its dependencies (pyte, psutil), so
there is nothing to install and no network needed. Unpack it anywhere and run `bin/pys`
(`pys.exe` on Windows; `pys-agents` and `pys-sessions` beside it); the folder still works after you move it. `release/bundle.py` builds
it: python-build-standalone's CPython (the one uv installs) with the release's wheel
installed into it, a launcher in place of pip's scripts (those hold an absolute path), and
Tk, IDLE and the C headers left out (about 35 MB packed). On macOS, a browser download is
quarantined: `xattr -dr com.apple.quarantine pys-*` before the first start.

Elsewhere, the sdist builds with a C compiler, or runs the pure-Python pyte engine without one.

## Test and measure

```bash
uv run pytest -s                                      # M0 done-criteria (spec §6)
uv run python bench/m0_speed.py --work <scratch dir>  # speed vs GNU screen (spec §8.1)
```

Results of each run are kept in [`bench/results/`](https://github.com/congzhangzh/py-screen/tree/main/bench/results/), one file per run, and [`bench/README.md`](https://github.com/congzhangzh/py-screen/blob/main/bench/README.md) tells how the speed evolved, one row per run.

## Platforms

Everything that differs between systems lives in
[`src/py_screen/platform/`](src/py_screen/platform/) (spec §5.2); the keeper, brain and
client import nothing else that is OS-specific.

| | Linux / macOS | Windows |
|--|--|--|
| ptys | `pty.fork` | ConPTY via [pywinpty](https://github.com/andfoy/pywinpty) |
| keeper ↔ brain ↔ client | Unix sockets (0600) in `$XDG_RUNTIME_DIR/pys/` | named pipes `\\.\pipe\pys-<user>-<dir hash>-*` |
| background server | `setsid` | hidden console (`CREATE_NO_WINDOW`) |
| attached terminal | raw tty, SIGWINCH | console VT mode, size polled every 250 ms |
| default shell | `$SHELL` | `%PYS_SHELL%`, else `%COMSPEC%` |

CI: every push runs the suite on Linux and macOS and `tests/test_rpc_smoke.py` on Windows.
`spike/win_check.py` runs too when the platform layer changes, or by hand (`platform`
workflow).

## Known gaps (M1)

- A mouse report split across two reads is passed on as keys (rare; the outer terminal
  writes each report at once).
- After a brain restart the screens are rebuilt from the keeper's last 2 MB per window; if
  that ring wrapped, older state is gone and full-screen apps get a `SIGWINCH` to repaint.
  Keeping the screens across a planned reload is open.
- Floods are bounded by pyte's speed (see "Floods").
- The scrollback isn't rewrapped on a resize; copy mode selects character-wise only
  (no line or block selection), and the paste buffer is lost on a brain reload.
- Windows: `pys attach` needs a real console (Windows Terminal or conhost, not mintty);
  a new window doesn't inherit the focused window's directory (it isn't read from the
  child yet), and the load widget is empty. The pty harness tests are POSIX-only, so
  Windows CI runs the RPC smoke test.
- Windows named pipes keep the default DACL (other local users may open them); instead
  every connection must first send a per-session key from the user-private runtime dir.
  A per-user DACL would close the pipe itself; still to do.

## Contributing

Issues with a way to reproduce them are welcome, and so are pull requests. To work on it:

```bash
git clone https://github.com/congzhangzh/py-screen && cd py-screen
uv tool install -e .     # pys runs this checkout; `pys reload` loads your edits
uv run pytest            # the suite, about a minute
```

Every push and pull request runs the suite on Linux and macOS and the RPC smoke test on Windows
([`ci.yml`](https://github.com/congzhangzh/py-screen/blob/main/.github/workflows/ci.yml)).
A commit's subject says what changed for a user; it is what the release notes list.
The demos at the top are recorded with [vhs](https://github.com/charmbracelet/vhs) from the
tapes in [`docs/`](https://github.com/congzhangzh/py-screen/tree/main/docs):
`docs/record-demo.sh` runs `demo.tape` in a clean environment, as a made-up user in a session
of its own; `docs/record-demo-agents.sh [docs/<tape>]` runs `demo-agents.tape`,
`demo-teams.tape` or `demo-settings.tape` in a container (user and host `demo`, pys built from
the checkout, stand-in agents). A new take gets a new version (`demo.v3.gif`) beside the old
one.

## License

MIT ([`LICENSE`](https://github.com/congzhangzh/py-screen/blob/main/LICENSE)). The bundled
libvterm is MIT as well ([`deps/libvterm/LICENSE`](https://github.com/congzhangzh/py-screen/blob/main/deps/libvterm/LICENSE)).
