"""The brain: everything that changes often. Restartable at any moment.

It holds no pty. It talks to the keeper (window output in, keys and resizes
out), keeps a screen per window, lays windows out in panes, renders them plus
captions and a status line to every attached client, handles keys, and answers
one-shot RPCs (`pys ls`, `send`...). Its layout is saved on every change, so a
reload keeps the splits.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
import time
import traceback
import zlib
from copy import deepcopy
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from wcwidth import wcswidth

from . import config as cfgmod
from . import about, mouse, platform, proto, settings, status, term, voice, watch
from .copymode import Copy
from .layout import Layout, Pane, Split

FRAME = 1 / 60                   # render at most 60 times a second
# What a program prints by itself (a busy agent's spinner) is drawn OUTPUT_FPS times a second,
# not at each change: a terminal without a graphics card draws its whole window for a frame of
# any size. What you do is drawn at once, and so is its answer:
KEY_LIVE = 1.0                   # after a key or a click, output is drawn at FRAME speed
# Such a frame stays on the screen for long, so it must not catch a program halfway through a
# redraw: it waits until the shown windows have been silent for a moment.
OUTPUT_PAUSE = 0.01              # this long without output in a shown window,
OUTPUT_PAUSE_MAX = 0.05          # but no longer than this (a flood never pauses)
CLIENT_HIGH_WATER = 1 << 20      # a client this far behind skips frames, then gets a full redraw
# The screen model is lossless: every byte a window writes is parsed, in order,
# hidden or shown, attached or not. Apps that draw by diff (Claude Code) write only
# the cells they think changed and never rewrite one they think is right, so a
# single lost byte would leave wrong cells for good; a lost mode switch (alternate
# screen, cursor keys, bracketed paste) would break input too.
# Parsing (pyte, ~0.75 MB/s of scrolling text) is the slow part, so the brain acks
# output to the keeper only once it is parsed: a window with CREDIT un-acked bytes is
# not read until the parser catches up, and a flooding app simply waits on its
# write, as under GNU screen. Parsing runs in steps of at most STEP_TIME, shown
# windows first, then the loop goes back to keys and frames, so typing stays quick.
SLICE = 2 * 1024                 # bytes per window per turn (~3 ms of scrolling text)
STEP_TIME = 0.002                # seconds of parsing before the loop gets control back:
                                 # a key's echo crosses ~4 loop turns, each may start with a step
KEY_GRACE = 0.1                  # after a key, hidden windows wait this long: nothing but
                                 # shown windows stands between the key and its echo

# Private modes the outer terminal must mirror, because it produces the input
# (cursor-key mode, bracketed paste).
# The mouse is not mirrored: the brain asks for SGR reports itself and routes
# each one to the pane under the pointer (see mouse.py and Brain.on_mouse).
SYNC_MODES = (1, 2004)
TITLE_MAX = 200                  # characters kept of a `pys title`
UPDATE_EVERY = 600.0             # seconds between checks that the daily look is due
OWNER_EVERY = 2.0                # seconds between checks that an agent title's owner runs
CHANGE_DELAY = 2.0               # seconds from a window change to the server record and
                                 # ON_CHANGE: a burst (a reload, a split) gives one run
# When the focused window ends, focus moves to another one by itself: the keys still coming
# (the rest of the Ctrl-D that ended it, a held key) were meant for the window that ended, so
# they are held, not sent on: for EXIT_GUARD s, longer while they keep coming in a burst (less
# than EXIT_GUARD_GAP s apart), EXIT_GUARD_MAX s at most. A focus change you make never is.
EXIT_GUARD = 1.0
EXIT_GUARD_GAP = 0.4
EXIT_GUARD_MAX = 3.0
LATE_SHOWN = 3.0       # seconds the status line says that a late Ctrl-D was dropped (client.LateEOF)
# OSC 9;4 states by how much they want you, for the one progress a client's terminal shows:
# error (2) > paused (4) > normal (1) > indeterminate (3).
PROGRESS_RANK = {2: 3, 4: 2, 1: 1, 3: 0}
START_FAIL = 2.0                 # a window that ends with an error this soon ended at once
CAPTION_TIMEOUT = 5.0            # seconds one CAPTION update may take; then the old text stays
HOOK_TIMEOUT = 60.0              # an ON_CHANGE run after a change is killed after this
WHEEL_LINES = 3                  # rows per wheel notch: scrollback, or arrow keys for a
                                 # full-screen app without mouse
WIDGET_COLORS = (33, 36, 32, 37)
# A window that wants you, in the status line and the window list: "ask" (it can't go on
# without you) white on red, "done" (its turn ended, it waits) black on green.
ATTN_COLORS = {"ask": "\x1b[0;97;41m", "done": "\x1b[0;30;42m"}
ATTN_LEVELS = ("ask", "done")
ATTN_WHY_MAX = 80

UP = (b"\x1b[A", b"\x1bOA", b"k")
DOWN = (b"\x1b[B", b"\x1bOB", b"j")
LESS = (b"\x1b[D", b"\x1bOD", b"h", b"-")              # the settings: a number down (as −)
MORE = (b"\x1b[C", b"\x1bOC", b"l", b"+", b"=")        # and up
F2 = (b"\x1bOQ", b"\x1b[12~")
ALT_TAB = (b"\x1b\t",)                         # Alt+Tab: ESC prefix + Tab
ALT_SHIFT_TAB = (b"\x1b\x1b[Z",)               # Alt+Shift+Tab: ESC prefix + back-tab (CSI Z)
SHIFT_PGUP, SHIFT_PGDN = b"\x1b[5;2~", b"\x1b[6;2~"

HELP = [
    ("c, C-c", "new window in the focused window's directory"),
    ("| / -", "split side by side / stacked, with a new window"),
    ("\\ / _", "empty split side by side / stacked"),
    ("h j k l", "move the focus between panes"),
    ("r, then h l j k =", "resize mode (any other key ends it)"),
    ("=", "equalise panes"),
    ("x / X", "close the pane / kill the window"),
    ("n / p / ! / v, 0-9", "next / previous / wants you / speaks; by number"),
    ("Space, prefix twice", "toggle to the last window"),
    ("w  \"  F2 / W", "window list (j k, Enter, Esc) / watch: read only"),
    (",", "rename the window"),
    ("S / g", "hide or show: the widgets / the group lines"),
    ("a", "send a literal prefix"),
    ("[ / ]", "copy mode (/ ? search, v select, y copy, q) / paste"),
    ("? / o", "this help / settings (buttons, status rows, mouse)"),
    ("d / C-l / R / Q", "detach / redraw / reload the brain / quit everything"),
]
NO_PREFIX = [
    ("Alt-0 .. Alt-9", "select a window"),
    ("Alt-Tab / Alt-Shift-Tab", "next / previous window, if the desktop passes them"),
    ("F2", "window list"),
    ("Shift-PgUp / PgDn", "scroll back / forward; any key goes back to live"),
]
# The status line's buttons after " pys " (shown while the mouse is on): a new window, the
# window list, the help. And the window list's close button at the end of each row, which asks once
# ("close? ✕") before it closes. Each glyph is one cell wide in every terminal: Neutral in
# East Asian Width (☰ is Wide, × and ≡ Ambiguous: two cells in a CJK locale).
NEW_TAB = " + "
GROUP_MAX = 16
SHARED = "shared"         # the group of the windows that serve every product (an edu for all)
GROUP_RE = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._-]{{0,{GROUP_MAX - 1}}}")
GROUP_COLORS = (36, 35, 32, 34, 33)   # a group's name on the status line, bold: by its name
LIST_TAB = " ▾ "
HELP_TAB = " ? "
# With ADVANCED, before the ? (which stays the last one, where you look for help): hide the
# group lines / bring them back, ⊟ ⊞ as a file tree's fold and unfold; Neutral too.
HIDE_TAB, SHOW_TAB = " ⊟ ", " ⊞ "
UPDATE_TAB = " ⇡ "     # a newer pys is out (UPDATE_CHECK, off by default); Neutral too
WATCH_TAB = " ◉ "      # what WATCH's programs run, read only; Neutral too
SMALL_COLS, SMALL_ROWS = 80, 24   # a terminal under either (a phone) keeps its own hide / show
CLOSE = " ✕ "
CLOSE_ASK = " close? ✕ "
MOUSE_HELP = [
    ("click", "focus a pane; mouse apps get the click too"),
    ("click a window in the status line", "select it; a middle-click kills it"),
    ("click a tab's speaker", "🔊 mutes that window's voice, 🔇 unmutes it"),
    ("click + in the status line", "a new window, in the folder of the one in front"),
    ("click ▾ in the status line", "the window list; ✕ on a row, twice, closes it"),
    ("click ? / ⊟ in the status line", "this help / hide the groups, ⊞ shows; ◉ watch"),
    ("click pys in the status line", "the settings (as prefix o)"),
    ("drag a border", "resize: a │ separator or a caption line"),
    ("wheel, touch drag", "scroll back the pane under it; arrows for vim, less"),
    ("Shift+drag", "your terminal selects; copy with its key, not C-c"),
]


def log(*a: object) -> None:
    print(time.strftime("%H:%M:%S"), "brain:", *a, file=sys.stderr, flush=True)


def width(s: str) -> int:
    w = wcswidth(s)
    return len(s) if w < 0 else w


def fit(s: str, n: int) -> str:
    """Cut or pad s to exactly n terminal cells."""
    out, w = [], 0
    for ch in s:
        cw = max(0, wcswidth(ch))
        if w + cw > n:
            break
        out.append(ch)
        w += cw
    return "".join(out) + " " * (n - w)


def fit_tail(s: str, n: int) -> str:
    """The last n terminal cells of s, padded on the left to exactly n."""
    out, w = [], 0
    for ch in reversed(s):
        cw = max(0, wcswidth(ch))
        if w + cw > n:
            break
        out.append(ch)
        w += cw
    return " " * (n - w) + "".join(reversed(out))


@dataclass
class Window:
    wid: int
    pid: int
    cmd: list[str]
    term: term.Term
    # Three titles, the first one set wins: `title` is set by hand (prefix , or a BIND
    # entry); `agent_title` by a program through `pys title`, so an agent can name its
    # window and still lose to the user's own rename; the app's own (OSC 0/2) is last, as an
    # app such as Claude Code rewrites it all the time (a spinner, the task).
    title: str | None = None
    agent_title: str | None = None
    # The process an agent title belongs to (`pys title --owner`): the title goes when
    # it does. `owner_start` is platform.proc_start's token, so a reused PID isn't it.
    owner: int | None = None
    owner_start: str | None = None
    pending: bytearray = field(default_factory=bytearray)   # raw output not parsed yet
    noack: int = 0               # bytes at the front of pending that the keeper replayed:
                                 # it doesn't count them as in flight, so they get no ack
    # The view of the scrollback: the pane shows the term's rows from -scroll, so scroll
    # rows of history sit above the screen's top rows. 0 = live. `seen` is term.pushed
    # when the view was last placed: rows pushed since then raise scroll by as many,
    # so what you are reading stays put while the app writes on.
    scroll: int = 0
    seen: int = 0
    home: tuple[int, int] | None = None   # (cols, rows) a normal client gave it; a guest's
    # size lasts only while a guest alone shows it (size_windows)
    copy: Copy | None = None     # copy mode on this window (prefix [)
    info: str | None = None      # the config's CAPTION text for it; None: its folder
    clip: bytes | None = None    # what its app last copied (OSC 52), for the brain to pass on
    # Its app wants you: "ask" (it can't go on without you: a bell, a notification, a
    # permission prompt) or "done" (it finished and waits: an agent's turn ended), set by
    # the app's own bell or by `pys attn`; cleared when the window gets the focus while a
    # client is attached (you saw it), or by `pys attn --clear`. See Brain.attend.
    attn: str | None = None
    attn_why: str = ""
    # The product group it belongs to (`pys group <name>`): all the windows that work for one
    # product, shown together on the status line. It is the window's, not its agent's: the
    # shell left behind still works there. None: in no group.
    group: str | None = None
    attn_at: float = 0.0
    # What its programs are doing now, by kind (`pys status`): the signs on its tab.
    statuses: dict[str, status.Status] = field(default_factory=dict)
    acting: status.Status | None = None   # the one a click's command is changing now
    # The agent that says itself, through its hook, when it wants you (pid, proc_start): while
    # it runs, a bell or notification from the window is no news (Claude Code sends one 60 s
    # after each turn as a reminder, which turned every finished window red). See Brain.rang.
    reporter: tuple[int, str] | None = None
    alert: bool = False          # its app rang since the brain last looked (term.take_alert)
    notes: list = field(default_factory=list)   # (title, body) its app sent, to pass on
    progress: tuple[int, int] | None = None      # its app's last OSC 9;4: (state, percent)
    born: float = 0.0            # when this brain spawned it (0: replayed, older)
    # Voice messages (voice.py): whether its programs' go on to your terminal (`pys voice
    # allow` or `deny`; None: VOICE decides), those it sent and nobody took yet, its last question and what became of it, the
    # messages in pieces under way (id → the client they go to, or why not), and how many came
    # in this second.
    voice_ok: bool | None = None
    voice_filter: voice.Filter = field(default_factory=voice.Filter)
    voice_new: list[bytes] = field(default_factory=list)
    voice_ask: dict | None = None
    voice_open: dict = field(default_factory=dict)
    voice_rate: tuple[int, int] = (0, 0)

    @classmethod
    def new(cls, wid: int, pid: int, cmd: list[str], cols: int, rows: int,
            scrollback: int = 0) -> "Window":
        return cls(wid, pid, cmd, term.new(cols, rows, scrollback))

    @property
    def name(self) -> str:
        return (self.title or self.agent_title or self.term.title
                or os.path.basename(self.cmd[0]))

    @property
    def watching(self) -> tuple[str, str] | None:
        """(source, id) if this window only shows what another program runs: read only."""
        return watch.of(self.cmd)

    def cwd(self) -> str | None:
        return platform.proc_cwd(self.pid)

    def parse(self, n: int) -> int:
        """Parse up to n pending bytes (the term keeps its parser state between pieces,
        so a cut inside an escape sequence is fine). Returns how many to ack."""
        data = bytes(self.pending[:n])
        del self.pending[:n]
        replayed = min(self.noack, len(data))
        self.noack -= replayed
        if replayed:                             # a copy in there was made long ago:
            self.feed(data[:replayed])           # replaying it must not copy it again,
            self.voice_new.clear()               # speak again,
            self.term.take_osc52()               # nor ring again (the state came back
            self.term.take_alert()               # with load_state), nor notify again;
            self.take_oscs(replayed=True)        # its progress is state: it comes back
        self.feed(data[replayed:])
        self.take_oscs()
        raw = self.term.take_osc52()
        if raw:
            self.clip = term.osc52(raw) or self.clip
        if self.term.take_alert():
            self.alert = True
        return len(data) - replayed

    def feed(self, data: bytes) -> None:
        """Voice messages come out first: they may sit inside the app's own sequences."""
        data, found = self.voice_filter.feed(data)
        self.voice_new += found
        self.term.feed(data)

    def take_oscs(self, replayed: bool = False) -> None:
        """Its app's notifications (to pass on) and progress (OSC 9;4), from the term."""
        for command, payload in self.term.take_oscs():
            if (p := term.progress(command, payload)) is not None:
                self.progress = p if p[0] else None
            elif not replayed and (n := term.note(command, payload)):
                self.notes.append(n)


@dataclass
class View:
    """What one client sees: its own layout (splits, and the focused pane, whose window is
    its current window), its size, its status rows, its last window (prefix Space). Each
    attached client has one, so switching in one never moves another; with no client the
    brain keeps the last one's (Brain.home), and a new client starts from a copy of the
    lead's."""
    layout: Layout = field(default_factory=Layout)
    cols: int = 80
    rows: int = 24
    status_h: int = 1                # the status line's rows (STATUS_LINES at most)
    status_shrink: bool = False      # it may give a row back at the next fit
    last: int | None = None


@dataclass
class Client:
    writer: asyncio.StreamWriter
    prefix: int = 0x01
    modes: set[int] = field(default_factory=set)
    stale: bool = True            # needs a full redraw
    panel: list[str] | None = None   # the rows an overlay last drew; None: no overlay up
    status: list[str] = field(default_factory=list)   # the status line's rows as last sent
    cursor: str = ""              # and the cursor ("": hidden)
    armed: bool = False           # the prefix was typed
    mode: str | None = None       # None | "list" | "rename" | "resize"
    list_idx: int = 0
    watch_rows: list = field(default_factory=list)   # the watch list: what the sources run
    watch_idx: int = 0
    watch_msg: str = ""           # what it says under them (loading, a source's error)
    list_close: int | None = None  # the window whose ✕ in the list was clicked once
    settings_idx: int = 0         # the settings panel's highlighted row
    settings_msg: str = ""        # what the last change said (where it is kept, or an error)
    settings_files: list = field(default_factory=list)   # "Files pys uses", read at open
    buf: str = ""
    grab: Pane | None = None      # the pane that got a press: its drag and release follow
    drag: tuple[Split, int] | None = None   # a border being dragged
    help_hits: dict[tuple[int, int], int] = field(default_factory=dict)  # (row, help column) → wid
    help_cw: int = 80             # the help's column width, to map a click to its column
    help_page: int = 0
    cols: int = 80                # this client's terminal: its view's size
    rows: int = 24
    view: View = field(default_factory=View)
    guest: bool = False           # `pys attach --guest`: never sizes a window a normal
    # client shows (it sees that one cropped)
    captions: dict = field(default_factory=dict)   # its panes' captions, last frame
    seen: float = 0.0             # when it last attached, resized or typed
    copy_wid: int | None = None   # the window this client's copy mode is on
    progress: tuple[int, int] | None = None   # the OSC 9;4 last sent to its terminal
    late: int = 0                 # Ctrl-Ds its client dropped (client.LateEOF), and until
    late_until: float = 0.0       # when its status line says so
    note: str = ""                # one line for this client on its status line (a click failed)
    note_until: float = 0.0
    voice_filter: voice.Filter = field(default_factory=voice.Filter)   # its input's
    voice_at: float = -voice.EXPECT   # when a voice message last went to its terminal


@dataclass
class Ask:
    """A voice message that went out and wants an answer."""
    w: Window
    c: Client
    typed: bool                   # its program reads the answer (r=1); else pys only keeps it
    at: float


class Brain:
    def __init__(self) -> None:
        self.wins: dict[int, Window] = {}
        self.order: list[int] = []
        self.home = View()                       # the view while no client is attached
        self.v = self.home                       # the view in effect: see use()
        self.sizer: Client | None = None         # the client whose panes size the windows
        self.widgets_shown: bool | None = None   # prefix S; None: SHOW_WIDGETS decides
        # The group lines hidden (⊟, prefix g), for small terminals and for the others: hiding
        # them on a phone leaves the desktop's as they are, and each is as you left it.
        self.hidden = {"small": False, "large": False}
        self.clients: list[Client] = []
        self.keeper_w: asyncio.StreamWriter | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.tag_n = 0
        self.render_handle: asyncio.TimerHandle | asyncio.Handle | None = None
        self.render_due = 0.0                    # when render_handle runs
        self.last_render = 0.0
        self.last_output = 0.0                   # when a shown window's output was last parsed
        self.status_dirty = True
        self.update_to: str | None = None        # the newer release ⇡ stands for
        self.update_wake = asyncio.Event()       # UPDATE_CHECK was turned on or off
        self.done = asyncio.Event()
        self.exit_code = 0
        self.ready = asyncio.Event()             # replay from the keeper finished
        self.cfg = cfgmod.load_config()
        self.state_path = proto.runtime_dir() / "layout.json"
        self.parse_handle: asyncio.Handle | asyncio.TimerHandle | None = None
        self.last_key = 0.0                      # for KEY_GRACE
        self.typing: Client | None = None        # who typed last (a read-only window tells them)
        self.voice_asks: dict[str, Ask] = {}     # by the message's id
        self.voice_tasks: set[asyncio.Task] = set()
        self.guard: dict | None = None           # keys held after the focused window ended
        self.parse_next = 0                      # round robin start, so no window starves
        self.redraw: set[int] = set()            # windows whose pane is drawn whole next frame
        self.paste_buf = ""                      # the last copy (prefix ] pastes it)
        # The server (keeper) this brain serves: its hello says; an older keeper doesn't.
        self.server = {"pid": os.getppid(), "started": time.time()}
        self.change_handle: asyncio.TimerHandle | None = None
        self.hook_task: asyncio.Task | None = None
        self.action_tasks: set[asyncio.Task] = set()   # clicks on a status sign under way
        self.hook_again = False                  # a change came while ON_CHANGE ran
        self.ending = False                      # pys kill / prefix Q: no more changes

    # ---- views: one per client ------------------------------------------------
    # The code below works on "the view in effect", self.v: the layout, the size, the
    # status rows and the last window are its. A client's keys and mouse run in its own
    # view, its frame is drawn in it, and anything else (a command from outside, a timer)
    # runs in the lead's: the normal client active last, else the guest active last.
    layout = property(lambda self: self.v.layout)
    cols = property(lambda self: self.v.cols)
    rows = property(lambda self: self.v.rows)

    @property
    def status_h(self) -> int:
        return self.v.status_h

    @status_h.setter
    def status_h(self, h: int) -> None:
        self.v.status_h = h

    @property
    def status_shrink(self) -> bool:
        return self.v.status_shrink

    @status_shrink.setter
    def status_shrink(self, b: bool) -> None:
        self.v.status_shrink = b

    @property
    def last(self) -> int | None:
        return self.v.last

    @last.setter
    def last(self, wid: int | None) -> None:
        self.v.last = wid

    def lead(self) -> Client | None:
        """The client a command from outside acts for."""
        return max(self.clients, key=lambda k: (not k.guest, k.seen), default=None)

    def use(self, c: Client | None = None) -> None:
        """Make c's view the one in effect (by default the lead's, or home with none)."""
        c = c or self.lead()
        self.v = c.view if c else self.home

    def size_class(self) -> str:
        """Which hide / show the view in effect goes by: a phone's or a desktop's."""
        return "small" if self.cols < SMALL_COLS or self.rows < SMALL_ROWS else "large"

    @property
    def folded(self) -> bool:
        """The view in effect shows no group lines: its status line is one row."""
        return self.hidden[self.size_class()]

    def toggle_groups(self, c: Client) -> None:
        """Hide the group lines, or bring them back, in every terminal of c's size class; c's
        window takes the rows. With nothing to hide it says so."""
        if not self.folded and not self.status_groups():
            self.say(c, "no group lines to hide: pys group puts a window in a group")
            return
        kind = self.size_class()
        self.hidden[kind] = not self.hidden[kind]
        self.shrink_all()
        v0 = self.v
        for v in self.views():
            self.v = v
            self.fit_status()
        self.v = v0
        self.relayout()                           # saves the state too

    def views(self) -> list[View]:
        return [c.view for c in self.clients] or [self.home]

    def shrink_all(self) -> None:
        """Every view's status line may give a row back (a window came or went)."""
        for v in self.views():
            v.status_shrink = True
        self.status_dirty = True

    # ---- small helpers ------------------------------------------------------
    @property
    def current(self) -> int | None:
        return self.layout.focus.wid

    def visible(self) -> set[int]:
        """The windows some client shows (or the home view, with none attached)."""
        return {p.wid for v in self.views() for p in v.layout.panes() if p.wid is not None}

    def focused_window(self) -> Window | None:
        return self.wins.get(self.current) if self.current is not None else None

    # ---- keeper link ------------------------------------------------------
    def to_keeper(self, frame: bytes) -> None:
        if self.keeper_w:
            self.keeper_w.write(frame)

    async def keeper_loop(self) -> None:
        r, self.keeper_w = await platform.connect(proto.keeper_sock(), limit=1 << 22)
        try:
            while True:
                kind, wid, body = await proto.read_frame(r)
                if kind == proto.DATA:
                    assert isinstance(body, bytes)
                    w = self.wins.get(wid)
                    if w:
                        w.pending += body
                        if not self.ready.is_set():           # the keeper's replay
                            w.noack += len(body)
                        self.schedule_parse()
                    else:                                     # a window we don't know yet
                        self.to_keeper(proto.pack_ctl({"op": "ack", "wid": wid, "n": len(body)}))
                else:
                    self.on_keeper_ctl(body)  # type: ignore[arg-type]
                # No yield per frame: storing a frame is cheap, and the frames already
                # buffered are bounded (a window gets CREDIT un-acked bytes, and acks come
                # only from parse_step, which runs between reads). Reading them all at once
                # gets a quiet window's echo past a flooding window's frames.
        except (asyncio.IncompleteReadError, ConnectionError):
            log("keeper link lost")
            self.quit(1)

    def on_keeper_ctl(self, m: dict) -> None:
        op = m["op"]
        if op == "hello":
            if "pid" in m:
                self.server = {"pid": m["pid"], "started": m["started"]}
            for x in m["windows"]:
                self.add_window(x)
        elif op == "replayed":
            self.load_state()
            self.ready.set()
            self.changed()                        # a brain start or reload
            # A new brain knows only the keeper's last 2 MB of each window; if the ring
            # wrapped, what came before is gone. The nudge (a SIGWINCH) asks full-screen
            # apps to repaint. Open: keep the screens across a planned reload instead.
            asyncio.get_running_loop().create_task(self.nudge(list(self.wins.values())))
        elif op == "spawned":
            w = self.add_window(m)
            w.born = time.monotonic()
            fut = self.pending.pop(m.get("tag") or "", None)
            if fut and not fut.done():
                fut.set_result(w)
        elif op == "spawn_failed":
            fut = self.pending.pop(m.get("tag") or "", None)
            if fut and not fut.done():
                fut.set_exception(OSError(m.get("error")))
        elif op == "exited":
            self.remove_window(m["wid"], m.get("code"))

    def add_window(self, x: dict) -> Window:
        w = Window.new(x["wid"], x["pid"], x["cmd"], x["cols"], x["rows"], self.cfg.scrollback)
        self.wins[w.wid] = w
        self.order.append(w.wid)
        w.home = (x["cols"], x["rows"])
        for v in self.views():
            if v.layout.focus.wid is None and len(v.layout.panes()) == 1:
                v.layout.focus.wid = w.wid
        self.shrink_all()
        if self.clients:
            self.schedule_render()                # its tab, before it prints anything
        self.changed()
        return w

    def start_failure(self, wid: int, code: int | None) -> str | None:
        """What a window that ended within START_FAIL s of its start, with an error, last
        wrote (the line pys's own child writes when it can't start the program), else its
        exit code; None for a window that ran."""
        w = self.wins.get(wid)
        if w is None or not code or time.monotonic() - w.born > START_FAIL:
            return None
        self.parse_all(w)
        lines = [l.strip() for l in w.term.display if l.strip()]
        return f"{lines[-1]} (exit {code})" if lines else f"exit {code}"

    def remove_window(self, wid: int, code: int | None = None) -> None:
        failed = self.start_failure(wid, code)
        if failed:
            log(f"window {wid} ended at once: {failed}")
        was_focused = self.layout.focus.wid == wid
        self.shrink_all()
        self.wins.pop(wid, None)
        if wid in self.order:
            self.order.remove(wid)
        v0 = self.v
        for v in self.views():                    # gone from every client's view
            self.v = v
            if self.last == wid:
                self.last = None
            for p in self.layout.panes():
                if p.wid == wid:
                    p.wid = self.hidden_candidate()
        self.v = v0
        if not self.order:
            log("last window exited; shutting down")
            if not self.ending:                   # after a kill: its record stays as it is
                self.ending = True
                self.write_record(ended=True)
            self.broadcast_ctl({"op": "bye"})
            self.to_keeper(proto.pack_ctl({"op": "shutdown"}))
            self.state_path.unlink(missing_ok=True)
            self.quit(0)
            return
        if was_focused and self.layout.focus.wid is not None:
            self.hold_keys(wid)
            if failed and self.guard:
                self.guard["failed"] = failed
        self.changed()
        self.relayout()

    def hold_keys(self, ended: int) -> None:
        """The focused window ended: hold the keys that follow (EXIT_GUARD)."""
        now = time.monotonic()
        self.guard = {"ended": ended, "now": self.layout.focus.wid, "held": 0,
                      "until": now + EXIT_GUARD, "max": now + EXIT_GUARD_MAX}
        self.status_dirty = True
        asyncio.get_running_loop().call_later(EXIT_GUARD + 0.05, self.guard_check)

    def guard_check(self) -> None:
        """Once the hold is over, the status line goes back to normal."""
        g = self.guard
        if g is None:
            return
        now = time.monotonic()
        if now < g["until"] and now < g["max"]:
            asyncio.get_running_loop().call_later(min(g["until"], g["max"]) - now + 0.05,
                                                  self.guard_check)
            return
        self.guard = None
        self.status_dirty = True
        if self.clients:
            self.schedule_render()

    def held_key(self, data: bytes) -> bool:
        """True when data is held back (the focused window just ended), not to be sent on."""
        g = self.guard
        if g is None or mouse.has_report(data):   # a click is aimed: it always goes
            return False
        now = time.monotonic()
        if now >= g["until"] or now >= g["max"]:
            return False
        g["until"] = max(g["until"], now + EXIT_GUARD_GAP)   # the burst goes on
        g["held"] += 1
        if g["held"] == 1:
            log(f"window {g['ended']} ended while focused: keys held, not sent to window {g['now']}")
        self.status_dirty = True
        if self.clients:
            self.schedule_render()
        return True

    def hidden_candidate(self) -> int | None:
        """A window this view doesn't show: its last one, else the newest."""
        vis = {p.wid for p in self.layout.panes() if p.wid is not None}
        if self.last is not None and self.last in self.wins and self.last not in vis:
            return self.last
        return next((w for w in reversed(self.order) if w not in vis), None)

    def schedule_parse(self) -> None:
        if isinstance(self.parse_handle, asyncio.TimerHandle):   # waiting out KEY_GRACE:
            self.parse_handle.cancel()                           # new output may be shown
            self.parse_handle = None
        if self.parse_handle is None:
            self.parse_handle = asyncio.get_running_loop().call_soon(self.parse_step)

    def parse_step(self) -> None:
        """Parse pending output for up to STEP_TIME: shown windows first, then the
        others round robin, SLICE bytes each per turn; ack what was parsed."""
        self.parse_handle = None
        todo = [w for w in self.wins.values() if w.pending]
        if not todo:
            return
        shown = self.visible() if self.clients else set()
        hidden = [w for w in todo if w.wid not in shown]
        typing = time.monotonic() - self.last_key
        if typing < KEY_GRACE and hidden:          # keys first: hidden output waits
            hidden = []
            if not any(w.wid in shown for w in todo):
                self.parse_handle = asyncio.get_running_loop().call_later(
                    KEY_GRACE - typing, self.parse_step)
                return
        k = self.parse_next % len(hidden) if hidden else 0
        self.parse_next += 1
        todo = [w for w in todo if w.wid in shown] + hidden[k:] + hidden[:k]
        deadline = time.monotonic() + STEP_TIME
        acks: dict[int, int] = {}
        parsed_shown = parsed_hidden = False
        while todo and time.monotonic() < deadline:
            for w in todo:
                acks[w.wid] = acks.get(w.wid, 0) + self.parse(w, SLICE)
                if w.wid in shown:
                    parsed_shown = True
                else:
                    parsed_hidden = True
                if time.monotonic() >= deadline:
                    break
            todo = [w for w in todo if w.pending]
        for wid, n in acks.items():
            if n and wid in self.wins:
                self.to_keeper(proto.pack_ctl({"op": "ack", "wid": wid, "n": n}))
        if parsed_hidden:
            self.status_dirty = True              # what its tab shows may have changed
        if parsed_shown:
            self.last_output = time.monotonic()
        if self.clients and (parsed_shown or parsed_hidden):
            self.schedule_output()
        if any(w.pending for w in self.wins.values()):
            self.schedule_parse()

    def parse(self, w: Window, n: int) -> int:
        """w.parse, and pass on what its app copied. Any window may copy, shown or not,
        like any terminal tab: the app is the one that decides."""
        was, name = w.progress, w.name
        acked = w.parse(n)
        if w.name != name:                        # its tab says so, shown or not
            self.status_dirty = True
        if w.clip is not None:
            self.copied(w.clip)
            w.clip = None
        if w.notes:
            self.forward_notes(w)
        if w.voice_new:
            pieces, w.voice_new = w.voice_new, []
            for piece in pieces:
                self.voice_out(w, piece)
        if w.progress != was:
            for c in self.clients:
                self.send_progress(c)
        if w.alert:
            w.alert = False
            self.rang(w)
        return acked

    # ---- notifications and progress, passed on to the terminal you attached from ----
    def forward_notes(self, w: Window) -> None:
        """w's app sent notifications (OSC 9, OSC 777;notify). Besides its mark (attend),
        each goes to every client whose current window is another one, as OSC
        777;notify;<title>;<body>, the title saying which window: Ghostty, iTerm2, Windows
        Terminal, foot show it as a toast or a tab dot; a terminal without them ignores it.
        The window in front of a client isn't passed on to it, as a terminal doesn't
        notify for its selected tab. FORWARD_NOTIFY = False keeps them in pys."""
        notes, w.notes = w.notes, []
        if not self.cfg.forward_notify:
            return
        out = "".join("\x1b]777;notify;" + term.clean(f"{w.name}: {t}" if t else w.name,
                                                      term.NOTE_TITLE_MAX).replace(";", ",")
                      + ";" + b + "\x07" for t, b in notes).encode("utf-8")
        for c in self.clients:
            if not c.writer.is_closing() and c.view.layout.focus.wid != w.wid:
                c.writer.write(proto.pack(proto.DATA, 0, out))

    def progress_for(self, c: Client) -> tuple[int, int]:
        """The one progress c's terminal shows (OSC 9;4): its current window's when that
        reports one, else the most severe of all windows' (error, paused, normal, busy),
        the highest percent among equals; (0, 0), none, when no window reports one or
        FORWARD_NOTIFY is False."""
        if not self.cfg.forward_notify:
            return 0, 0
        w = self.wins.get(c.view.layout.focus.wid) if c.view.layout.focus.wid is not None else None
        if w and w.progress:
            return w.progress
        ps = [x.progress for x in self.wins.values() if x.progress]
        return max(ps, key=lambda p: (PROGRESS_RANK[p[0]], p[1])) if ps else (0, 0)

    def send_progress(self, c: Client, want: tuple[int, int] | None = None) -> None:
        """Tell c's terminal its progress when it changed (a window's report, a switch, a
        window that ended); once after attaching, so a bar left from before goes."""
        want = self.progress_for(c) if want is None else want
        if want == c.progress or c.writer.is_closing():
            return
        c.progress = want
        osc = f"\x1b]9;4;{want[0]};{want[1]}\x07" if want[0] else "\x1b]9;4;0\x07"
        c.writer.write(proto.pack(proto.DATA, 0, osc.encode("ascii")))

    # ---- voice messages (voice.py) ----------------------------------------------
    def voice_out(self, w: Window, piece: bytes) -> None:
        """w's program sent a voice message, or a piece of one: on to the terminal typed in
        last, as it is, when w is allowed; only one, or two would speak. Shown or not doesn't
        matter. Refused, its sender hears why, once, if it asked."""
        m = voice.marks(piece)
        second = int(time.monotonic())
        w.voice_rate = (second, w.voice_rate[1] + 1 if w.voice_rate[0] == second else 1)
        if m is None or m.get("a") == "r":        # an answer comes only from a terminal
            return
        i, more, now = voice.ident(m), m.get("m") == "1", time.monotonic()
        typed = m.get("r") == "1"
        ask = not more and (typed or m.get("a") == "?")
        to = w.voice_open.pop(i, None)            # the rest of one goes where it began
        if to is None:
            to = self.typing if self.typing in self.clients else self.lead()
        if not self.voice_allowed(w) or to is None:
            to = "off"
        elif w.voice_rate[1] > voice.RATE:
            to = "full"
        elif m["text"] == "bad":
            to = "bad"
        elif isinstance(to, Client) and (to not in self.clients or to.writer.is_closing()):
            to = "off"
        if ask and isinstance(to, Client):
            self.voice_asks = {k: a for k, a in self.voice_asks.items()
                               if now - a.at <= voice.ANSWER_WAIT}
            if i in self.voice_asks:              # whose answer would it be?
                to = "bad"
        if more:                                  # one refused piece refuses the rest
            while len(w.voice_open) >= voice.OPEN_MAX:
                del w.voice_open[next(iter(w.voice_open))]
            w.voice_open[i] = to
        if isinstance(to, Client):
            to.writer.write(proto.pack(proto.DATA, 0, piece))
            to.voice_at = now
            if ask:
                self.voice_asks[i] = Ask(w, to, typed, now)
                w.voice_ask = {"id": i, "state": None, "from": None, "at": time.time()}
        elif ask and w.voice_rate[1] <= voice.RATE:   # a flood gets no flood of answers
            self.voice_answer(w, i, to, typed, "pys")

    def voice_allowed(self, w: Window) -> bool:
        return self.cfg.voice if w.voice_ok is None else w.voice_ok

    def voice_in(self, c: Client, piece: bytes) -> None:
        """A voice message in c's input: its terminal's answer. It counts only for a question
        that went to c and is still open; anything else is dropped here."""
        m = voice.marks(piece)
        if m is None or m.get("a") != "r" or m.get("s") not in voice.STATES:
            return
        a = self.voice_asks.get(voice.ident(m))
        if a is None or a.c is not c or time.monotonic() - a.at > voice.ANSWER_WAIT:
            return
        del self.voice_asks[voice.ident(m)]
        self.voice_answer(a.w, voice.ident(m), m["s"], a.typed, "terminal")

    def voice_answer(self, w: Window, i: str, state: str, typed: bool, by: str) -> None:
        """What became of w's question, for `pys ls --json`; and to its program, if that reads
        it, unless an agent runs there: in its input line it would be typed text."""
        w.voice_ask = {"id": i, "state": state, "from": by, "at": time.time()}
        if not typed:
            return

        async def give() -> None:
            agent = await asyncio.to_thread(voice.agent_in, w.pid)   # reads every process
            if not agent and self.wins.get(w.wid) is w:
                self.to_window(w, voice.answer(i, state))
        t = asyncio.get_running_loop().create_task(give())
        self.voice_tasks.add(t)
        t.add_done_callback(self.voice_tasks.discard)

    def voice_keys(self, c: Client, data: bytes) -> bytes:
        """c's input without the answers in it. An ESC that ends a read is the Escape key; it
        waits (ESC_HOLD) for more only while an answer may be on its way."""
        data, found = c.voice_filter.feed(data)
        for piece in found:
            self.voice_in(c, piece)
        if not c.voice_filter.inside and time.monotonic() - c.voice_at > voice.EXPECT:
            data += c.voice_filter.flush()
        return data

    # ---- attention: a window whose app waits for you ---------------------------
    def attend(self, w: Window, level: str | None, why: str = "") -> bool:
        """Mark w as wanting you (level "ask" or "done"), or clear it (None). The window
        in front of you is never marked: it is the focused one while a client is attached,
        so you see it already. Returns whether w is marked now."""
        if level is not None and w.wid == self.current and self.clients:
            level = None
        if level == "done" and w.attn == "ask":
            # A request outranks a finish: an agent that ends its turn on a question marks
            # itself ask (`pys attn ask`), and its Stop hook's done right after must not
            # turn that red to green. Only you seeing it, or your next prompt, clears it.
            return True
        if (w.attn, w.attn_why) != (level, why if level else ""):
            w.attn, w.attn_why = level, why if level else ""
            w.attn_at = time.time() if level else 0.0
            self.status_dirty = True
            self.schedule_render()
            self.save_state()
        return w.attn is not None

    def rang(self, w: Window) -> None:
        """w's app rang the bell or sent a notification: a guess that it wants you. What a
        program says itself (`pys attn`, an agent's hook) is better than that guess: it
        never replaces a request's own words, and it counts for nothing while the agent
        that reports for the window runs."""
        if w.reporter and platform.proc_start(w.reporter[0]) == w.reporter[1]:
            return
        w.reporter = None
        if w.attn != "ask":
            self.attend(w, "ask", "bell")

    def saw_focused(self) -> None:
        """The focused window is in front of a client now: what it wanted, you saw."""
        w = self.focused_window()
        if w and w.attn and self.clients:
            self.attend(w, None)

    def next_attn(self) -> int | None:
        """The next window after the focused one (in the status line's order) that wants
        you, "ask" before "done"; None if none does."""
        if not self.order:
            return None
        i = self.order.index(self.current) if self.current in self.order else -1
        ring = self.order[i + 1:] + self.order[:i + 1]
        for level in ("ask", "done"):
            for wid in ring:
                if self.wins[wid].attn == level:
                    return wid
        return None

    # ---- statuses: what a window's programs are doing (`pys status`) -------------
    def set_status(self, w: Window, kind: str, s: status.Status | None) -> None:
        if w.statuses.get(kind) == s:
            return
        if s is None:
            w.statuses.pop(kind, None)
        else:
            w.statuses[kind] = s
        self.save_state()                         # no ON_CHANGE: it comes and goes too often
        self.status_dirty = True
        self.schedule_render()

    def next_playing(self) -> int | None:
        """The next window after the focused one whose voice is playing."""
        i = self.order.index(self.current) if self.current in self.order else -1
        for wid in self.order[i + 1:] + self.order[:i + 1]:
            if (v := self.wins[wid].statuses.get("voice")) and v.state == "playing":
                return wid
        return None

    def say(self, c: Client, text: str) -> None:
        """One line on c's status line for a moment."""
        c.note, c.note_until = text, time.monotonic() + LATE_SHOWN
        self.status_dirty = True
        self.schedule_render()
        asyncio.get_running_loop().call_later(LATE_SHOWN + 0.05, self.note_over)

    def note_over(self) -> None:
        self.status_dirty = True
        self.schedule_render()

    async def status_action(self, c: Client, w: Window, kind: str) -> None:
        """A click on a status sign: run its command (status.ACTIONS). The program tells pys
        its new state, so the sign changes only when it really did."""
        st = w.statuses[kind]
        argv = status.action(kind, st)
        if argv is None or w.acting is st:        # a second click before the sign changed
            return
        w.acting, why, proc = st, "", None
        try:
            if (exe := status.find(argv[0])) is None:
                why = "not found"
            else:
                proc = await asyncio.create_subprocess_exec(
                    exe, *argv[1:], stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                    env=status.action_env(kind, st, w.wid,
                                          os.path.realpath(proto.runtime_dir())))
                _, err = await asyncio.wait_for(proc.communicate(), status.ACTION_TIMEOUT)
                if proc.returncode:
                    lines = err.decode("utf-8", "replace").strip().splitlines()
                    why = term.clean(lines[-1], 120) if lines else f"exit {proc.returncode}"
        except asyncio.TimeoutError:
            why = f"no answer in {status.ACTION_TIMEOUT:.0f} s"
            if proc and proc.returncode is None:
                proc.kill()
        except OSError as e:
            why = str(e)
        finally:
            if w.acting is st:
                w.acting = None
        log(f"window {w.wid}: click on {kind} {st.state}: {' '.join(argv)}: {why or 'ok'}")
        if why:
            self.say(c, f"{argv[0]}: {why}")

    def parse_all(self, w: Window) -> None:
        """Parse everything w has pending now (a capture wants the exact screen)."""
        n = self.parse(w, len(w.pending))
        if n:
            self.to_keeper(proto.pack_ctl({"op": "ack", "wid": w.wid, "n": n}))

    async def nudge(self, wins: list[Window]) -> None:
        """Change each pty's size by one row and back: SIGWINCH makes full-screen apps
        repaint what replayed or dropped bytes could not rebuild."""
        for w in wins:
            s = w.term
            self.to_keeper(proto.pack_ctl({"op": "resize", "wid": w.wid,
                                           "cols": s.columns, "rows": max(1, s.lines - 1)}))
        await asyncio.sleep(0.05)
        for w in wins:
            s = w.term
            self.to_keeper(proto.pack_ctl({"op": "resize", "wid": w.wid,
                                           "cols": s.columns, "rows": s.lines}))

    async def spawn(self, cmd: list[str] | None = None, cwd: str | None = None,
                    size: tuple[int, int] | None = None, env: dict | None = None) -> Window:
        """A new window. env (`pys new --env`) goes to the keeper for that window's process
        only: the brain keeps it nowhere and never logs it."""
        self.tag_n += 1
        tag = f"t{self.tag_n}"
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[tag] = fut
        cmd = cmd or [platform.default_shell()]
        f = self.layout.focus
        cols, rows = size or ((f.w, f.text_h) if f.w else (self.cols, self.rows - 2))
        self.to_keeper(proto.pack_ctl({"op": "spawn", "cmd": cmd, "cwd": cwd, "tag": tag,
                                       "cols": cols, "rows": rows,
                                       **({"env": env} if env else {})}))
        v = self.v                                # another client may run meanwhile
        try:
            return await asyncio.wait_for(fut, 5)
        finally:
            self.v = v

    # ---- layout, selection ---------------------------------------------------
    def activate(self, c: Client) -> None:
        """c attached, resized or typed: its view takes its terminal's size, and it becomes
        the view in effect. The windows' sizes follow the normal client active last (as
        tmux's window-size latest), so they change only when that client or its size does."""
        c.seen = time.monotonic()
        self.use(c)
        v, sizer = c.view, self.size_lead()
        if (v.cols, v.rows) != (c.cols, c.rows):
            v.cols, v.rows = c.cols, c.rows
            v.status_shrink = True
            self.fit_status()
            self.relayout()
        elif sizer is not self.sizer:
            self.relayout()

    def follow_latest(self) -> None:
        """A client left: the windows take their sizes from the clients still here (a
        window a guest alone showed goes back to its home size)."""
        self.use()
        self.relayout()

    def size_lead(self) -> Client | None:
        return max((k for k in self.clients if not k.guest), key=lambda k: k.seen, default=None)

    def relayout(self) -> None:
        """Place every view's panes, give each window its size (size_windows), redraw,
        save. Every change of focus and every attach comes here, so this is where a
        window's attention mark goes when you get to it."""
        v0 = self.v
        for v in self.views():
            self.v = v
            self.saw_focused()
            self.layout.place(self.cols, self.rows - self.status_h)
            panes = self.layout.panes()
            bare = not self.cfg.captions and len(panes) == 1   # a split keeps them: they
            for p in panes:                       # part stacked panes and show the focus
                p.bare = bare
        self.v = v0
        self.size_windows()
        self.mark_all_stale()
        self.save_state()

    def size_windows(self) -> None:
        """A window's size is its pane's in the client that shows it, normal clients
        before guests, the one active last first; a guest never sizes a window a normal
        client shows (it sees it cropped). A window no normal client shows goes back to
        its home size, the last a normal client gave it, at once, shown or not: so a
        guest that leaves or moves on leaves no window at its size."""
        self.sizer = self.size_lead()
        want: dict[int, tuple[int, int, bool]] = {}
        clients = sorted(self.clients, key=lambda k: (not k.guest, k.seen), reverse=True)
        for layout, guest in ([(k.view.layout, k.guest) for k in clients] or
                              [(self.home.layout, False)]):
            for p in layout.panes():
                if p.wid in self.wins and p.wid not in want:
                    want[p.wid] = (p.w, p.text_h, guest)
        for w in self.wins.values():
            if w.wid in want:
                cols, rows, guest = want[w.wid]
                if not guest:
                    w.home = (cols, rows)
            elif w.home:
                cols, rows = w.home
            else:
                continue
            if (w.term.columns, w.term.lines) != (cols, rows) and cols > 0 and rows > 0:
                w.term.resize(rows, cols)
                self.to_keeper(proto.pack_ctl({"op": "resize", "wid": w.wid,
                                               "cols": cols, "rows": rows}))

    def select(self, wid: int) -> None:
        """Show wid in the focused pane, or move the focus to the pane already showing it."""
        if wid not in self.wins or wid == self.current:
            return
        if self.current is not None:
            self.last = self.current
        pane = self.layout.pane_of(wid)
        if pane:
            self.layout.focus = pane
        else:
            self.layout.focus.wid = wid
        self.relayout()

    def step(self, d: int) -> None:
        if self.order:
            i = self.order.index(self.current) if self.current in self.order else -1
            self.select(self.order[(i + d) % len(self.order)])

    def mark_all_stale(self) -> None:
        for c in self.clients:
            c.stale = True
        self.status_dirty = True
        self.schedule_render()

    # ---- state across reloads ------------------------------------------------
    def save_state(self) -> None:
        """The lead's view (its layout, its last window) and every window's names, marks,
        groups and order, for the next brain."""
        v0 = self.v
        self.use()
        try:
            self.save_view()
        finally:
            self.v = v0

    def save_view(self) -> None:
        def enc(n):
            if isinstance(n, Pane):
                return {"pane": n.wid, "focus": n is self.layout.focus}
            return {"vertical": n.vertical, "weights": n.weights,
                    "children": [enc(c) for c in n.children]}
        state = {"layout": enc(self.layout.root), "last": self.last,
                 "titles": {w.wid: w.title for w in self.wins.values() if w.title},
                 "agent_titles": {w.wid: w.agent_title for w in self.wins.values()
                                  if w.agent_title},
                 "owners": {w.wid: [w.owner, w.owner_start] for w in self.wins.values()
                            if w.owner is not None},
                 "attn": {w.wid: [w.attn, w.attn_why, w.attn_at] for w in self.wins.values()
                          if w.attn},
                 "reporters": {w.wid: w.reporter for w in self.wins.values() if w.reporter},
                 "groups": {w.wid: w.group for w in self.wins.values() if w.group},
                 "voice": {w.wid: w.voice_ok for w in self.wins.values()
                           if w.voice_ok is not None},
                 "statuses": {w.wid: {k: [s.state, s.id, s.owner, s.owner_start]
                                      for k, s in w.statuses.items()}
                              for w in self.wins.values() if w.statuses},
                 "order": self.order, "hidden": self.hidden}
        if self.widgets_shown is not None:
            state["widgets_shown"] = self.widgets_shown
        try:
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as e:
            log("save_state:", e)

    def load_state(self) -> None:
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        focus: list[Pane] = []

        def dec(d):
            if "pane" in d:
                p = Pane(d["pane"] if d["pane"] in self.wins else None)
                if d.get("focus"):
                    focus.append(p)
                return p
            return Split(d["vertical"], [dec(c) for c in d["children"]], list(d["weights"]))
        try:
            self.layout.root = dec(state["layout"])
        except (KeyError, TypeError):
            return
        panes = self.layout.panes()
        self.layout.focus = focus[0] if focus else panes[0]
        seen: set[int] = set()
        for p in panes:                           # a window shows in one pane at most
            if p.wid in seen:
                p.wid = None
            elif p.wid is not None:
                seen.add(p.wid)
        if self.layout.focus.wid is None and self.order:
            self.layout.focus.wid = self.hidden_candidate()
        self.last = state.get("last") if state.get("last") in self.wins else None
        for k, t in state.get("titles", {}).items():
            if int(k) in self.wins:
                self.wins[int(k)].title = t
        for k, t in state.get("agent_titles", {}).items():
            if int(k) in self.wins:
                self.wins[int(k)].agent_title = t
        for k, g in state.get("groups", {}).items():
            if int(k) in self.wins and isinstance(g, str):
                self.wins[int(k)].group = g
        for k, ok in state.get("voice", {}).items():
            if int(k) in self.wins:
                self.wins[int(k)].voice_ok = ok is True
        for k, (pid, start) in state.get("owners", {}).items():
            if int(k) in self.wins:                # owner_loop drops it if it's gone
                self.wins[int(k)].owner, self.wins[int(k)].owner_start = pid, start
        for k, v in state.get("attn", {}).items():
            if int(k) in self.wins and isinstance(v, list) and len(v) == 3 \
                    and v[0] in ATTN_LEVELS:
                w = self.wins[int(k)]
                w.attn, w.attn_why, w.attn_at = v[0], str(v[1]), float(v[2])
        for k, r in state.get("reporters", {}).items():
            if int(k) in self.wins and isinstance(r, list) and len(r) == 2:
                self.wins[int(k)].reporter = (r[0], r[1])
        for k, sts in state.get("statuses", {}).items():
            if int(k) in self.wins and isinstance(sts, dict):   # owner_loop drops one whose
                self.wins[int(k)].statuses = {                  # owner is gone
                    kind: status.Status(*v) for kind, v in sts.items()
                    if isinstance(v, list) and len(v) == 4}
        if isinstance(state.get("widgets_shown"), bool):
            self.widgets_shown = state["widgets_shown"]
        hidden = state.get("hidden")
        if isinstance(hidden, dict):
            self.hidden.update({k: v for k, v in hidden.items()
                                if k in self.hidden and isinstance(v, bool)})
        order = [w for w in state.get("order", []) if w in self.wins]
        self.order = order + [w for w in self.order if w not in order]

    # ---- rendering ----------------------------------------------------------
    def schedule_render(self) -> None:
        """A frame as soon as FRAME allows."""
        self.render_at(self.last_render + FRAME, self.render)

    def schedule_output(self) -> None:
        """A frame for what programs printed: OUTPUT_FPS a second, unless you just typed. The
        first one after a quiet time waits only for the program to finish its redraw."""
        now = time.monotonic()
        every = 1 / self.cfg.output_fps
        if every <= FRAME or now - self.last_key < KEY_LIVE:
            self.schedule_render()
        else:
            self.render_at(max(self.last_render + every, now + OUTPUT_PAUSE), self.render_output)

    def render_at(self, due: float, draw: Callable[[], None]) -> None:
        """One frame is planned at a time: the sooner one wins, and draws everything."""
        if self.render_handle is not None:
            if due >= self.render_due:
                return
            self.render_handle.cancel()
        self.render_due = due
        loop, wait = asyncio.get_running_loop(), due - time.monotonic()
        self.render_handle = loop.call_soon(draw) if wait <= 0 else loop.call_later(wait, draw)

    def render_output(self) -> None:
        """The frame schedule_output planned, once the shown windows pause."""
        now, due = time.monotonic(), self.render_due
        if now - self.last_output < OUTPUT_PAUSE and now < due + OUTPUT_PAUSE_MAX:
            self.render_handle = asyncio.get_running_loop().call_later(
                OUTPUT_PAUSE, self.render_output)        # render_due stays: it is overdue
        else:
            self.render()

    # A view is the size of the terminal a frame is drawn for: (cols, rows). The layout
    # has the active client's size; another client's view crops it to its own terminal,
    # with its status line on its own bottom row. Nothing is drawn past a view's edge or
    # on its status row, so a frame always fits the terminal it lands in.
    def view(self, c: Client | None) -> tuple[int, int]:
        return (c.cols, c.rows) if c else (self.cols, self.rows)

    def line(self, t: term.Term, y: int, p: Pane, vc: int | None = None, back: int = 0) -> str:
        """Pane row y: the term's row y + p.off - back (back > 0 reaches into the
        scrollback)."""
        w = p.w if vc is None else min(p.w, vc - p.x)
        return f"\x1b[{p.y + y + 1};{p.x + 1}H" + t.row(y + p.off - back, w)

    def row_off(self, w: Window, p: Pane) -> int:
        """The rows of w's screen above pane p's top: 0, unless another client gave the
        window more rows than p has (a guest's view); then the ones that keep its cursor
        in the pane, so a shell's prompt and what an app types stay in sight."""
        extra = w.term.lines - p.text_h
        if extra <= 0 or w.copy or w.scroll:
            return 0
        return max(0, min(w.term.cursor[1] - p.text_h + 1, extra))

    def shown(self, p: Pane, y: int, vc: int, vr: int) -> bool:
        """Pane row y (the caption is y = p.h - 1) is inside view (vc, vr)."""
        return p.x < vc and p.y + y < vr - self.status_h

    def caption(self, p: Pane, vc: int | None = None) -> str:
        if p.bare:                                # CAPTIONS off: the text has the row
            return ""
        w = self.wins.get(p.wid) if p.wid is not None else None
        label = f" {p.wid} {w.name} " if w else " (empty) "
        if w and w.copy:
            label += f"[copy {w.scroll}/{w.copy.t.history}] "
        elif w and w.scroll:                      # where the view is in the scrollback
            label += f"[{w.scroll}/{w.term.history}] "
        # after the name: the config's CAPTION for this window (e.g. where an agent in it
        # really works), else, and until its first update, the folder of its shell
        rest = f" {w.info if w.info is not None else cfgmod.home_path(w.cwd())} " if w else ""
        if w and w.watching:
            rest = " ◉ read only: nothing you type reaches it "
        focused = p is self.layout.focus
        a, b = ("\x1b[0;30;43m", "\x1b[0;33;40m") if focused else ("\x1b[0;37;100m", "\x1b[0;90;40m")
        pw = p.w if vc is None else min(p.w, vc - p.x)
        lw = min(width(label), pw)
        return (f"\x1b[{p.y + p.h};{p.x + 1}H{a}{fit(label, lw)}{b}{fit(rest, pw - lw)}\x1b[0m")

    def pane_full(self, p: Pane, vc: int, vr: int) -> str:
        if not self.shown(p, 0, vc, vr):
            return ""
        pw = min(p.w, vc - p.x)
        w = self.wins.get(p.wid) if p.wid is not None else None
        out = []
        if w:
            s = w.copy.t if w.copy else w.term    # copy mode: the frozen view
            for y in range(p.text_h if w.copy else min(s.lines - p.off, p.text_h)):
                if not self.shown(p, y, vc, vr):
                    continue
                marked = w.copy.render(y - w.scroll, pw) if w.copy else None
                out.append(f"\x1b[{p.y + y + 1};{p.x + 1}H{marked}" if marked is not None
                           else self.line(s, y, p, vc, w.scroll))
        else:
            out.extend(f"\x1b[{p.y + y + 1};{p.x + 1}H\x1b[0m{' ' * pw}" for y in range(p.text_h)
                       if self.shown(p, y, vc, vr))
        if self.shown(p, p.h - 1, vc, vr):
            out.append(self.caption(p, vc))
        return "".join(out)

    def separators(self, vc: int, vr: int) -> str:
        return "".join(f"\x1b[{y + i + 1};{x + 1}H\x1b[0;90m│\x1b[0m"
                       for x, y, h in self.layout.separators for i in range(h)
                       if x < vc and y + i < vr - self.status_h)

    def status_line(self, c: Client | None = None) -> list[str]:
        """The status line: its rows at the bottom of the view, each with its place, so one
        can be sent without the others (render_client). Without groups the window
        tabs flow like text from its first row, after " pys + "; with groups, see
        status_layout. The widgets sit at the right of its last row. A mode (rename, copy,
        resize, the key hold) says what it does on the last row."""
        cols, rows = self.view(c)
        h = self.status_h
        msg = self.status_message(c, cols)
        right_parts, right_w = ([], 0) if msg is not None else self.status_right(cols)
        left, left_w = self.status_left(h)
        tabs, labels, prow, _ = self.status_layout(right_w, cols, h)
        items: list[list[tuple[int, str, int]]] = [[] for _ in range(h)]
        items[prow].append((0, left, left_w))
        for text, color, x, r in labels:
            items[r].append((x, f"{color}{text}\x1b[0m", width(text)))
        for wid, label, x, r in tabs:
            if msg is not None and r == h - 1:
                continue
            color = ("\x1b[0;30;43m" if wid == self.current else
                     ATTN_COLORS.get(self.wins[wid].attn, ""))
            items[r].append((x, f"{color}{label}\x1b[0m" if color else label, width(label)))
        out = []
        for i in range(h):
            row = f"\x1b[{rows - h + i + 1};1H"
            line, used = "", 0                    # a gap (a product's next row) is blank
            for x, text, w in sorted(items[i], key=lambda it: it[0]):
                line += " " * max(0, x - used) + text
                used = max(used, x + w)
            if i == h - 1 and msg is not None:
                out.append(row + msg)
            elif i == h - 1:
                own = h > 1 and bool(labels) and not any(r == i for *_, r in tabs)
                out.append(row + line + self.status_gap(cols - used - right_w, own)
                           + "".join(right_parts) + "\x1b[0m")
            else:
                out.append(row + line + "\x1b[0m" + " " * max(0, cols - used))
        return out

    def groups(self) -> list[str]:
        """The product groups, in the order their first window comes."""
        out: list[str] = []
        for wid in self.order:
            g = self.wins[wid].group
            if g and g not in out:
                out.append(g)
        return out

    def status_groups(self) -> list[str]:
        """The groups the status line shows: none while GROUPS is off (the plain flow of
        tabs, for one who doesn't use them or wants the rows), the windows keep theirs."""
        return self.groups() if self.cfg.groups else []

    OTHERS = "others"                     # the name of the line for the windows in no group

    @staticmethod
    def group_color(g: str | None) -> str:
        if g is None:                     # the windows in no group: plain, dim name
            return "\x1b[0;90m"
        return f"\x1b[0;1;{GROUP_COLORS[zlib.crc32(g.encode()) % len(GROUP_COLORS)]}m"

    def product_lines(self) -> list[tuple[str, str, list]]:
        """The status line's product lines, in order: (name, its colour, its items), an item
        a window (its wid) or a name inside the line ((text, colour)). Each group, then one
        line for the windows that serve every product (the group "shared") and those in no
        group ("others"): shared first, then "others│" on the same line, or just the one
        that has windows."""
        gs = [g for g in self.status_groups() if g != SHARED]
        out = [(g, self.group_color(g), [w for w in self.order if self.wins[w].group == g])
               for g in gs]
        shared = [w for w in self.order if self.wins[w].group == SHARED]
        loose = [w for w in self.order if not self.wins[w].group]
        if shared and loose:
            out.append((SHARED, self.group_color(SHARED),
                        shared + [(f" {self.OTHERS}│", self.group_color(None))] + loose))
        elif shared:
            out.append((SHARED, self.group_color(SHARED), shared))
        elif loose:
            out.append((self.OTHERS, self.group_color(None), loose))
        return out

    def tab_label(self, wid: int, short: bool = False) -> str:
        """A tab: its number, flag, the signs of its statuses, its name. The signs come
        before the name, so they are never cut and don't move when the name changes."""
        w = self.wins[wid]
        flag = ("*" if wid == self.current else "!" if w.attn else
                "-" if wid == self.last else "")
        sign = status.sign(w.statuses)
        return f" {wid}{flag} " + (f"{sign} " if sign else "") + ("" if short else f"{w.name} ")

    def tab_status(self, wid: int, cell: int) -> str | None:
        """The kind of the status whose sign is at this cell of wid's tab, whole or short."""
        w = self.wins[wid]
        sign = status.sign(w.statuses)
        if not sign:
            return None
        return status.hit(w.statuses, cell - (width(self.tab_label(wid, True)) - width(sign) - 1))

    def status_layout(self, right_w: int, cols: int | None = None, h: int = 1
                      ) -> tuple[list[tuple[int, str, int, int]], list[tuple[str, str, int, int]],
                                 int, bool]:
        """Where everything goes on a status line of h rows: (tabs [(wid, label, x, row)],
        line names [(text, colour, x, row)], the row " pys " and its buttons start, all
        whole). Without groups (or GROUPS off): status_tabs, " pys " on the first row. With
        groups, the product lines (product_lines): on one row when it holds every tab whole
        (" pys + ▾ ? ", then each line led by its name, "name│"); else a line each, the
        names padded to one column, and pys's own row last, which holds no window: the
        buttons, the motto and its maker, the widgets. A line whose tabs don't fit goes on
        on more rows of its own, under its name; only when the rows run out (h) does a tab
        show short (" 7 "), and on a terminal too short for every line the windows of the
        lines left out go on pys's row. fit_status picks h."""
        cols = self.cols if cols is None else cols
        if self.folded:
            return *self.folded_tabs(right_w, cols), 0, True
        if not self.status_groups():
            tabs, fits = self.status_tabs(right_w, cols, h)
            return tabs, [], 0, fits
        x0 = self.status_left(h)[1]
        lines = self.product_lines()
        tabs: list[tuple[int, str, int, int]] = []
        labels: list[tuple[str, str, int, int]] = []
        fits = True

        def place(items: list, x: int, rows: list[int], start: int, end: int) -> int:
            """Place items (windows, and names inside a line) on the given rows (each from
            `start`, the first from x), whole where they fit, moving on a row when one is
            full; on the last row a window shows short, a name that doesn't fit ends it."""
            nonlocal fits
            i = 0
            for it in items:
                while True:
                    full = self.tab_label(it) if isinstance(it, int) else it[0]
                    if x + width(full) <= end:
                        if isinstance(it, int):
                            tabs.append((it, full, x, rows[i]))
                        else:
                            labels.append((full, it[1], x, rows[i]))
                        x += width(full)
                        break
                    if i + 1 < len(rows):             # on to this line's next row
                        i, x = i + 1, start
                        continue
                    fits = False
                    short = self.tab_label(it, True) if isinstance(it, int) else None
                    if short and x + width(short) <= end:
                        tabs.append((it, short, x, rows[i]))
                        x += width(short)
                    break
            return x

        if h == 1:
            x, end = x0, max(0, cols - right_w)
            for name, color, items in lines:
                x = place([(f" {name}│", color)] + items, x, [0], 0, end)
            return tabs, labels, 0, fits
        shown = lines[:h - 1]                    # a terminal too short for every line
        rest = [it for *_, items in lines[h - 1:] for it in items if isinstance(it, int)]
        namew = max(width(name) for name, *_ in shown) + 2
        rows_for = self.group_rows([items for *_, items in shown], namew, cols, h - 1)
        r = h - 1 - sum(rows_for)
        for (name, color, items), n in zip(shown, rows_for):
            labels.append((f" {name}{' ' * (namew - 2 - width(name))} ", color, 0, r))
            place(items, namew, list(range(r, r + n)), namew, cols)
            r += n
        if rest:
            place(rest, x0, [h - 1], x0, max(0, cols - right_w))
        return tabs, labels, h - 1, fits

    def folded_tabs(self, right_w: int, cols: int
                    ) -> tuple[list[tuple[int, str, int, int]], list[tuple[str, str, int, int]]]:
        """The one row while the group lines are hidden: (tabs, labels) as status_layout. The
        window in front, then only those you'd miss: red (it asks you), a voice or another
        sign, green (its turn ended), short (" 7! "); those that don't fit are a count (" +4 ",
        in the most urgent one's colour), a button that opens the window list. The front
        window's tab is whole only when that costs none of the others its place."""
        x, end = self.status_left(1)[1], max(0, cols - right_w)
        rank = {"ask": 0, "done": 2}
        others = sorted((wid for wid in self.order if wid != self.current and
                         (self.wins[wid].attn or status.sign(self.wins[wid].statuses))),
                        key=lambda wid: rank.get(self.wins[wid].attn or "", 1))
        short = [(wid, self.tab_label(wid, True)) for wid in others]
        tabs: list[tuple[int, str, int, int]] = []
        if self.current in self.wins:
            whole = self.tab_label(self.current)
            fits = x + width(whole) + sum(width(t) for _, t in short) <= end
            label = whole if fits else self.tab_label(self.current, True)
            if x + width(label) <= end:
                tabs.append((self.current, label, x, 0))
                x += width(label)
        labels: list[tuple[str, str, int, int]] = []
        for i, (wid, label) in enumerate(short):
            left = len(short) - i - 1             # those after it: room for their count
            if x + width(label) + (width(f" +{left} ") if left else 0) > end:
                more = f" +{left + 1} "
                if x + width(more) <= end:
                    labels.append((more, ATTN_COLORS.get(self.wins[wid].attn or "", "\x1b[0m"),
                                   x, 0))
                break
            tabs.append((wid, label, x, 0))
            x += width(label)
        return tabs, labels

    def group_rows(self, lines: list[list], namew: int, cols: int,
                   avail: int | None = None) -> list[int]:
        """The rows each product line (its items) needs, every tab whole, after a name
        column of namew; with avail, cut to fit: one row each first, then the rest in order."""
        need = []
        for items in lines:
            n, x = 1, namew
            for it in items:
                lw = width(self.tab_label(it) if isinstance(it, int) else it[0])
                if x + lw > cols and x > namew:
                    n, x = n + 1, namew
                x += lw
            need.append(n)
        if avail is None:
            return need
        out, extra = [1] * len(lines), max(0, avail - len(lines))
        for i, n in enumerate(need):
            add = min(n - 1, extra)
            out[i] += add
            extra -= add
        return out

    def status_gap(self, n: int, own_row: bool = False) -> str:
        """The blank between the tabs and the widgets, n cells: the motto, dim and centred,
        when it fits whole with room to spare (SLOGAN, on by default); else blank. On pys's
        own row of the product lines (own_row: no tabs there) the motto and its maker,
        where that fits. It only fills what is empty: the tabs and the widgets are placed
        before it is."""
        n = max(0, n)
        if not self.cfg.slogan:
            return " " * n
        text = next((t for t in ((about.SLOGAN, about.MOTTO) if own_row else (about.MOTTO,))
                     if n >= width(t) + 6), None)
        if text is None:
            return " " * n
        left = (n - width(text)) // 2
        return " " * left + "\x1b[0;90m" + text + "\x1b[0m" + " " * (n - left - width(text))

    def status_message(self, c: Client | None, cols: int) -> str | None:
        """What a mode shows in place of the last row's tabs and widgets, if one is on."""
        if c and c.mode == "rename":
            return "\x1b[0;30;46m" + fit(f" title for window {self.current}: {c.buf}▏",
                                         cols) + "\x1b[0m"
        if c and c.mode == "copy":
            w = self.wins.get(c.copy_wid) if c.copy_wid is not None else None
            if w and w.copy:
                return "\x1b[0;30;46m" + fit(w.copy.status(), cols) + "\x1b[0m"
        if c and c.mode == "resize":
            return "\x1b[0;30;46m" + fit(" resize: h/l width, j/k height, = equal, "
                                         "other key ends", cols) + "\x1b[0m"
        if c and time.monotonic() < c.late_until:
            return "\x1b[0;30;43m" + fit(
                f" Ctrl-D ×{c.late} not sent: this terminal had just come to the front; "
                "press it again if you mean this window ", cols) + "\x1b[0m"
        if c and time.monotonic() < c.note_until:
            return "\x1b[0;30;43m" + fit(f" {c.note} ", cols) + "\x1b[0m"
        if g := self.guard:
            held = f"{g['held']} key{'s' if g['held'] != 1 else ''} held, " if g["held"] else ""
            if g.get("failed"):
                return "\x1b[0;30;43m" + fit(
                    f" window {g['ended']} ended at once: {g['failed']} ", cols) + "\x1b[0m"
            return "\x1b[0;30;43m" + fit(
                f" window {g['ended']} ended: {held}keys wait a moment before they go to "
                f"window {g['now']} ", cols) + "\x1b[0m"
        return None

    def fit_status(self) -> bool:
        """Give the status line the rows its tabs need, up to STATUS_LINES (and never so
        many that no pane row is left): it grows as soon as a tab would be left out, and
        gives a row back only after a window opened or ended or the terminal was resized.
        So a title or a widget that changes its length (an agent's busy / free) can't
        make every pane jump by a row, and each app redraw. Hidden group lines: one row.
        True if the rows changed."""
        if self.folded:
            changed, self.status_h, self.status_shrink = self.status_h != 1, 1, False
            return changed
        right_w = self.status_right()[1]
        if self.status_groups():                  # one row, or the product lines + pys's own
            top = max(1, self.rows - 2)
            if self.status_layout(right_w, None, 1)[3]:
                need = 1
            else:
                lines = self.product_lines()
                namew = max(width(name) for name, *_ in lines) + 2
                need = min(sum(self.group_rows([items for *_, items in lines], namew,
                                               self.cols)) + 1, top)
        else:
            top = max(1, min(self.cfg.status_lines, self.rows - 2))
            need = next((n for n in range(1, top + 1) if self.status_tabs(right_w, None, n)[1]),
                        top)
        shrink, self.status_shrink = self.status_shrink, False
        h = self.status_h
        if need > h or (shrink and need < h):
            h = need
        h = min(h, top)                           # a terminal too short for the rows it had
        changed, self.status_h = h != self.status_h, h
        return changed

    def status_buttons(self, h: int) -> list[tuple[str, int]]:
        """The buttons after " pys " on a status line of h rows: (label, start column). Only
        while the mouse is on (a button you can't click would only take room) and BUTTONS
        is not False (you know the keys and want the room for the tabs). ? is always the last.
        Only with ADVANCED, before it: ⊟ hides the group lines, where there are any, ⊞ brings
        them back (also with BUTTONS = False), ◉ lists what WATCH's programs run. Without
        it prefix g brings them back, and so does turning ADVANCED off in the settings. ⇡ says
        a newer pys is out, only with UPDATE_CHECK, which is off until you turn it on."""
        out, x = [], 5
        if not self.cfg.mouse:
            return out
        buttons, advanced = self.cfg.buttons, self.cfg.advanced
        bs = [NEW_TAB, LIST_TAB] if buttons else []
        if advanced and self.folded:
            bs.append(SHOW_TAB)
        elif advanced and buttons and h > 1 and self.status_groups():
            bs.append(HIDE_TAB)
        if advanced and buttons and self.cfg.watch:
            bs.append(WATCH_TAB)
        if self.update_to:
            bs.append(UPDATE_TAB)
        if buttons:
            bs.append(HELP_TAB)
        for b in bs:
            out.append((b, x))
            x += width(b)
        return out

    def status_left(self, h: int = 1) -> tuple[str, int]:
        """What starts a status line of h rows: " pys " and its buttons; and its width, where
        the window tabs start."""
        bs = self.status_buttons(h)
        text = "\x1b[0;30;46m pys " + "".join(f"\x1b[0;1;36m{b}" for b, _ in bs) + "\x1b[0m"
        return text, 5 + sum(width(b) for b, _ in bs)

    def status_right(self, cols: int | None = None) -> tuple[list[str], int]:
        """The widgets, cut to fit: they get at most two thirds of the line after " pys + ",
        so the window tabs keep a third. A widget that doesn't fit is cut from its left
        ("…" marks the cut) and the ones before it are dropped, so the last widgets (load,
        clock) stay. Without the cut, a long widget ran past the bottom-right corner and
        the terminal scrolled by a line on every status redraw. Hidden (prefix S), only a
        config error stays, as it says why the config does nothing."""
        shown = self.cfg.show_widgets if self.widgets_shown is None else self.widgets_shown
        texts = [wd.text for wd in self.cfg.widgets if wd.text] if shown else []
        if self.cfg.error:
            texts.insert(0, self.cfg.error)
        cols = self.cols if cols is None else cols
        budget = max(0, cols - self.status_left()[1] - cols // 3)
        right_parts: list[str] = []
        right_w = 0
        for i in range(len(texts) - 1, -1, -1):
            seg = f" {texts[i]} "
            color = f"\x1b[0;{WIDGET_COLORS[i % len(WIDGET_COLORS)]};40m"
            room = budget - right_w
            if width(seg) > room:
                if room >= 3:
                    right_parts.insert(0, color + "…" + fit_tail(seg, room - 1))
                    right_w = budget
                break
            right_parts.insert(0, color + seg)
            right_w += width(seg)
        return right_parts, right_w

    def status_tabs(self, right_w: int, cols: int | None = None, rows: int = 1
                    ) -> tuple[list[tuple[int, str, int, int]], bool]:
        """The window labels that fit in a status line of `rows` rows: ([(wid, label,
        start column, row)], all of them whole). They flow in order like text, a row
        after " pys + " first, then whole rows, then the last row up to the widgets; a
        label goes to the next row when it doesn't fit (cut only when it is wider than a
        whole row). On the last row they go, whole, until one doesn't fit. A window that
        wants you (attn) or has a status sign is never left out for that: room for a short
        label (" 7! ") is kept on the last row for each one further on, so it shows short
        there."""
        cols = self.cols if cols is None else cols
        x0 = self.status_left()[1]
        short = {wid: self.tab_label(wid, True) for wid in self.order
                 if self.wins[wid].attn or status.sign(self.wins[wid].statuses)}
        keep = sum(width(t) for t in short.values())      # room kept for those further on
        full = True                                       # whole labels still fit
        out: list[tuple[int, str, int, int]] = []
        r, x = 0, x0
        for wid in self.order:
            if wid in short:
                keep -= width(short[wid])
            label: str | None = self.tab_label(wid)
            while True:
                last = r == rows - 1
                end = max(0, cols - right_w) if last else cols
                if full and x + width(label) + (keep if last else 0) <= end:
                    break
                if full and not last:
                    if x > (x0 if r == 0 else 0):         # something on this row: wrap
                        r, x = r + 1, 0
                        continue
                    label = fit(label, max(0, end - x))   # wider than a whole row
                    break
                full = False
                if wid in short and x + width(short[wid]) + keep <= end:
                    label = short[wid]
                else:
                    label = None
                break
            if label is None:
                continue
            out.append((wid, label, x, r))
            x += width(label)
        return out, full

    def list_close_label(self, c: Client, wid: int) -> str:
        """The close button at the end of wid's row in the window list ("" with the mouse
        off): ✕, or "close? ✕" after one click on it, so a slip can't kill a window."""
        if not self.cfg.mouse:
            return ""
        return CLOSE_ASK if c.list_close == wid else CLOSE

    def window_list(self, c: Client) -> list[str]:
        area = c.rows - self.status_h
        c.list_idx = max(0, min(c.list_idx, len(self.order) - 1))   # a window may have gone
        gw = max((width(w.group or "") for w in self.wins.values()), default=0)
        gw = gw + 2 if gw else 0                  # a Group column only when one is set
        rows = [fit(" Num  Title" + " " * 20 + ("Group".ljust(gw) if gw else "") + "Dir", c.cols)]
        for i, wid in enumerate(self.order):
            w = self.wins[wid]
            mark = "!" if w.attn else " "
            btn = self.list_close_label(c, wid)
            grp = fit(w.group or "", gw) if gw else ""
            sign = status.sign(w.statuses)
            name = f"{sign} {w.name}" if sign else w.name
            text = fit(f" {wid:>3}{mark} {fit(name, 24)} {grp}{cfgmod.home_path(w.cwd())}",
                       max(0, c.cols - width(btn)))
            rows.append((i, text, btn))
        out = [f"\x1b[1;1H\x1b[0;30;46m{rows[0]}\x1b[0m"]
        for y, (i, text, btn) in enumerate(rows[1:area], start=1):
            attn = self.wins[self.order[i]].attn
            attr = ("\x1b[0;30;43m" if i == c.list_idx else
                    ATTN_COLORS.get(attn, "\x1b[0m") if attn else "\x1b[0m")
            battr = "\x1b[0;97;41m" if btn == CLOSE_ASK else "\x1b[0;1;31m"
            out.append(f"\x1b[{y + 1};1H{attr}{text}{battr}{btn}\x1b[0m")
        for y in range(len(rows), area):
            out.append(f"\x1b[{y + 1};1H\x1b[0m{' ' * c.cols}")
        return out

    # ---- watching what another program runs (watch.py) -----------------------------
    def open_watch(self, c: Client) -> None:
        """The watch list: what the config's WATCH sources run now. They answer while it is up."""
        if not self.cfg.watch:
            self.say(c, "nothing to watch: WATCH in the config names the programs (see the README)")
            return
        c.mode, c.watch_rows, c.watch_idx, c.watch_msg = "watch", [], 0, "asking…"
        self.schedule_render()
        t = asyncio.get_running_loop().create_task(self.fill_watch(c))
        self.action_tasks.add(t)
        t.add_done_callback(self.action_tasks.discard)

    async def fill_watch(self, c: Client) -> None:
        got = await asyncio.gather(*(watch.listing(k, v) for k, v in self.cfg.watch.items()))
        c.watch_rows = [r for rows, _ in got for r in rows]
        errors = [e for _, e in got if e]
        c.watch_msg = " · ".join(errors) if errors else "" if c.watch_rows else "nothing runs now"
        self.schedule_render()

    def watch_list(self, c: Client) -> list[str]:
        area = c.rows - self.status_h
        c.watch_idx = max(0, min(c.watch_idx, len(c.watch_rows) - 1))
        sw = max((width(r["source"]) for r in c.watch_rows), default=0) + 2
        tw = max((width(r["state"]) for r in c.watch_rows), default=0) + 2
        lines = [(self.title_bar(" watch: read only", c.cols), "\x1b[0;30;46m")]
        for i, r in enumerate(c.watch_rows):
            lines.append((f" {fit(r['source'], sw)}{fit(r['state'], tw)}{r['name']}",
                          "\x1b[0;30;43m" if i == c.watch_idx else "\x1b[0m"))
        if c.watch_msg:
            lines.append((f" {c.watch_msg}", "\x1b[0;33m"))
        lines += [("", ""), (" Enter or a click opens one · q closes", "\x1b[0;90m")]
        return [f"\x1b[{y + 1};1H{(lines[y][1] or chr(27) + '[0m') if y < len(lines) else chr(27) + '[0m'}"
                f"{fit(lines[y][0] if y < len(lines) else '', c.cols)}\x1b[0m" for y in range(area)]

    async def watch_open(self, c: Client, i: int) -> None:
        """Show row i in a read-only window of its source's group, or go to the one that does."""
        c.mode = None
        self.schedule_render()
        if not 0 <= i < len(c.watch_rows):
            return
        r = c.watch_rows[i]
        cmd = self.cfg.watch.get(r["source"])
        if cmd is None:
            return
        wid = next((w.wid for w in self.wins.values()
                    if w.watching == (r["source"], r["id"])), None)
        if wid is None:
            w = await self.spawn(watch.argv(r["source"], r["id"], cmd))
            w.title = r["name"]
            self.set_group(w, r["source"])
            wid = w.wid
        self.use(c)
        self.select(wid)

    def help_sections(self, c: Client) -> list[list[str]]:
        """The help as sections: the windows first (what you'd switch to), then the keys."""
        wins = [" windows (a digit or a click selects one)"]
        for wid in self.order:
            w = self.wins[wid]
            flag = ("*" if wid == self.current else "!" if w.attn else
                    "-" if wid == self.last else " ")
            wins.append(f"   {wid:>2}{flag} {fit(w.name, 20)} {cfgmod.home_path(w.cwd())}")
        pfx = "C-" + chr(c.prefix + 0x60) if c.prefix < 0x1B else "C-" + chr(c.prefix + 0x40)
        out = [wins, [f" keys: prefix {pfx}, then"] + [f"   {k:<23} {v}" for k, v in HELP]]
        if self.cfg.bind:
            out.append([" from your config (prefix, then)"]
                       + [f"   {k:<23} {t}: {' '.join(a)}" for k, (t, a) in self.cfg.bind.items()])
        out.append([" without the prefix"] + [f"   {k:<23} {v}" for k, v in NO_PREFIX])
        if self.cfg.mouse:
            out.append([" mouse"] + [f"   {k:<23} {v}" for k, v in MOUSE_HELP])
        return out

    def help_columns(self, c: Client) -> tuple[list[list[tuple[str, int | None]]], int, int]:
        """Flow the help sections into columns of the help's height. A section that runs
        past the bottom continues at the top of the next column under its heading, marked
        "(more)"; a heading never sits alone at the bottom. Returns the
        columns, how many fit side by side (only as many as fit without cutting a key's
        text) and the height. Rows carry the wid of a window row, for digits and clicks."""
        h = max(1, c.rows - self.status_h - 3)   # between title + blank and the footer
        secs = self.help_sections(c)
        need = max(width(t) for sec in secs[1:] for t in sec) + 2
        per_page = max(1, min(3, c.cols // need))
        cols: list[list[tuple[str, int | None]]] = [[]]
        for i, sec in enumerate(secs):
            wids: list[int | None] = [None] + list(self.order) if i == 0 else [None] * len(sec)
            rows = list(zip(sec, wids))
            if cols[-1] and len(cols[-1]) + 3 > h:
                cols.append([])                  # no room for the heading and a line
            elif cols[-1]:
                cols[-1].append(("", None))
            cols[-1].append(rows[0])
            for r in rows[1:]:
                if len(cols[-1]) >= h:
                    cols.append([(rows[0][0] + " (more)", None)])
                cols[-1].append(r)
        return cols, per_page, h

    def help_pages(self, c: Client) -> int:
        cols, per_page, _ = self.help_columns(c)
        return -(-len(cols) // per_page)

    def help_screen(self, c: Client) -> list[str]:
        cols, per_page, h = self.help_columns(c)
        pages = -(-len(cols) // per_page)
        c.help_page %= pages
        shown = cols[c.help_page * per_page:(c.help_page + 1) * per_page]
        cw = c.cols // per_page
        area = c.rows - self.status_h
        c.help_hits, c.help_cw = {}, cw
        lines = [self.title_bar(" py-screen help", c.cols), ""]
        for k in range(h):
            parts = []
            for j, col in enumerate(shown):
                text, wid = col[k] if k < len(col) else ("", None)
                if wid is not None:
                    c.help_hits[(k + 2, j)] = wid
                parts.append(fit(text, cw))
            lines.append("".join(parts))
        foot = " a digit selects a window · other keys close"
        if pages > 1:
            foot = f" page {c.help_page + 1}/{pages} · Space: more ·" + foot
        lines.append(foot)
        out = []
        for y in range(area):
            attr = "\x1b[0;30;46m" if y == 0 else "\x1b[0m"
            text = lines[y] if y < len(lines) else ""
            out.append(f"\x1b[{y + 1};1H{attr}{fit(text, c.cols)}\x1b[0m")
        return out

    # ---- the settings panel ---------------------------------------------------------
    SETTINGS_TOP = 2                      # the panel's first setting row on the screen
    SETTINGS_VALUE_W = 7                  # its value column: "on", "off", "− 3 +", "− 12 +"
    SETTINGS_WHAT_W = max(width(r[2]) for r in settings.ROWS)   # the longest "what it is"
    SETTINGS_VALUE_X = 3 + SETTINGS_WHAT_W + 1                   # where the value starts

    def settings_arrow(self, i: int, x: int) -> int:
        """-1 / +1 if column x of setting row i is on its − / + (or the cell beside it: a
        finger is not a pin), else 0."""
        key, fieldname = settings.ROWS[i][:2]
        if not settings.numeric(key):
            return 0
        shown = f"− {getattr(self.cfg, fieldname)} +"
        at = self.SETTINGS_VALUE_X + max(0, self.SETTINGS_VALUE_W - len(shown))
        left, right = at, at + len(shown) - 1
        return -1 if abs(x - left) <= 1 else 1 if abs(x - right) <= 1 else 0

    @staticmethod
    def title_bar(title: str, cols: int) -> str:
        """An overlay's title, with what this pys is and who made it at the right, quiet:
        the whole line where it fits beside the title, else the version alone (a phone),
        else the title alone."""
        for right in (f"{about.line()} ", f"{about.version()} "):
            gap = cols - width(title) - width(right)
            if gap >= 2:
                return title + " " * gap + right
        return title

    def open_settings(self, c: Client) -> None:
        c.mode, c.settings_idx, c.settings_msg = "settings", 0, ""
        try:
            c.settings_files = settings.files()
        except Exception as e:                   # an odd file must not stop the panel
            c.settings_files = [("⚠", "files", "", f"could not read them: {e!r}")]
            log(f"settings: files: {e!r}")
        self.schedule_render()

    def settings_screen(self, c: Client) -> list[str]:
        """The settings panel: one row per setting, its value and where it comes from."""
        area = c.rows - self.status_h
        lines: list[tuple[str, str]] = [(self.title_bar(" py-screen settings", c.cols),
                                          "\x1b[0;30;46m"), ("", "")]
        for i, (key, fieldname, what, _values) in enumerate(settings.ROWS):
            v = getattr(self.cfg, fieldname)
            shown = ("on" if v else "off") if isinstance(v, bool) else f"− {v} +"
            src = self.cfg.origin.get(key)
            src = "set here" if src == settings.FILE else f"from {src}" if src else "default"
            pad = " " * (self.SETTINGS_WHAT_W - width(what))   # by cells, not chars
            text = f"   {what}{pad} {shown:>{self.SETTINGS_VALUE_W}}   {src}"
            lines.append((text, "\x1b[0;30;43m" if i == c.settings_idx else ""))
        lines += [("", ""),
                  (" a click or Enter changes a row · − + or ←→ step a number, a digit "
                   "sets it · ↑↓ · q closes", ""),
                  (f" kept in {cfgmod.home_path(str(settings.path()))}, which wins over "
                   "config.py", "\x1b[0;90m")]
        if c.settings_msg:
            lines.append((f" {c.settings_msg}", "\x1b[0;33m"))
        if c.settings_files:
            lines += [("", ""), (" Files pys uses", "\x1b[0;1;36m")]
            for state, kind, where, what in c.settings_files:
                attr = {"⚠": "\x1b[0;33m", "✗": "\x1b[0;31m"}.get(state, "")
                lines.append((f"   {state} {kind:<8} {what:<34} {where}", attr))   # a cut
                # takes the path's end, never what it is
        out = []
        for y in range(area):
            text, attr = lines[y] if y < len(lines) else ("", "")
            out.append(f"\x1b[{y + 1};1H{attr or chr(27) + '[0m'}{fit(text, c.cols)}\x1b[0m")
        return out

    def change_setting(self, c: Client, i: int, value=None) -> None:
        """Set setting i to value (by default its next one, round to the first after the
        last): at once, and kept in the panel's file."""
        key, fieldname, _what, _values = settings.ROWS[i]
        if value is None:
            value = settings.step(key, getattr(self.cfg, fieldname))
        now = getattr(self.cfg, fieldname)
        if value == now and type(value) is type(now):          # at an end already
            end = ("" if not settings.numeric(key) else
                   ", the most here; more in config.py" if value >= max(_values) else
                   ", the least" if value <= min(_values) else "")
            c.settings_msg = f"{key} = {value!r}{end}"
            return
        setattr(self.cfg, fieldname, value)
        if key == "SHOW_WIDGETS":
            self.widgets_shown = None             # prefix S's choice gives way to this one
        if key in ("STATUS_LINES", "GROUPS"):
            self.shrink_all()                     # fewer rows may be allowed now
        if key == "ADVANCED" and not value:       # ⊞ goes with it: no terminal without keys
            self.hidden = dict.fromkeys(self.hidden, False)    # (a phone) keeps them hidden
        try:
            values = settings.read()
            values[key] = value
            settings.write(values)
            self.cfg.origin[key] = settings.FILE
            c.settings_msg = f"{key} = {value!r}"
        except OSError as e:
            c.settings_msg = f"{key} = {value!r} for now; not kept: {e}"
            log(f"settings: {c.settings_msg}")
        if key == "UPDATE_CHECK":
            self.update_wake.set()
        if key == "MOUSE" and not value:
            c.settings_msg += " · the mouse is off: Enter on this row turns it on"
        self.fit_status()
        self.relayout()

    def render(self) -> None:
        self.render_handle = None
        self.last_render = time.monotonic()
        if not self.clients:
            return                                # parse later, when someone looks
        if self.status_dirty:
            fit = False
            for c in self.clients:
                self.v = c.view
                fit = self.fit_status() or fit
            self.use()
            if fit:
                self.relayout()                   # this frame draws the new layout whole
        # What changed in each shown window, taken once for every client that shows it.
        changed: dict[int, set[int]] = {}
        whole_w = set(self.redraw)                # drawn whole: a scrolled view moved
        for wid in self.visible():
            w = self.wins.get(wid)
            if w is None:
                continue
            ys = w.term.take_dirty()
            self.settle(w)
            if w.copy:                            # frozen: live output shows when it ends
                ys = set()
            elif w.scroll and ys:                 # rows sit lower than the term has them
                whole_w.add(wid)
            changed[wid] = ys
        self.redraw.clear()
        for c in self.clients:
            self.v = c.view
            self.render_client(c, changed, whole_w)
        self.use()
        self.status_dirty = False

    def render_client(self, c: Client, changed: dict[int, set[int]], whole_w: set[int]) -> None:
        """c's frame, in its own view (self.v is c's): only what differs from what c's
        terminal shows, and no frame at all when nothing does. A hidden window that prints
        brings us here many times a second, and each frame makes the terminal draw. A stale
        client (new, resized, redrawn with C-l, an overlay closed) gets everything."""
        if c.writer.is_closing():
            return
        if c.writer.transport.get_write_buffer_size() > CLIENT_HIGH_WATER:
            c.stale = True                        # slow client: skip, redraw fully later
            return
        self.send_progress(c)                     # its current window may have changed
        vc, vr = c.cols, c.rows
        all_panes = self.layout.panes()
        dirty_rows, whole_panes = [], []
        for p in all_panes:
            w = self.wins.get(p.wid) if p.wid is not None else None
            if w is None:
                continue
            off = self.row_off(w, p)
            if w.wid in whole_w or off != p.off:  # its rows moved in the pane: all of them
                p.off = off
                whole_panes.append(p)
            else:
                dirty_rows.append((p, w.term, sorted(y - off for y in changed.get(w.wid, ())
                                                     if 0 <= y - off < p.text_h)))
        captions = {id(p): self.caption(p) for p in all_panes}
        recaption = [p for p in all_panes if c.captions.get(id(p)) != captions[id(p)]]
        c.captions = captions                     # a title or cwd change redraws its caption

        def body_dirty() -> str:
            parts = [self.line(s, y, p, vc) for p, s, ys in dirty_rows for y in ys
                     if self.shown(p, y, vc, vr)]
            parts.extend(self.caption(p, vc) for p in recaption if self.shown(p, p.h - 1, vc, vr))
            parts.extend(self.pane_full(p, vc, vr) for p in whole_panes)
            return "".join(parts)

        def body_full() -> str:
            return ("\x1b[0m\x1b[2J" + "".join(self.pane_full(p, vc, vr) for p in all_panes)
                    + self.separators(vc, vr))

        fw = self.focused_window()
        f = self.layout.focus
        want: set[int] = set()
        cursor: tuple[int, int] | None = None     # where the focused app's cursor shows
        show_cursor = False
        lvl = max(mouse.level(fw.term.mode) if fw else 0, 1002 if self.cfg.mouse else 0)
        mouse_want = {lvl, mouse.SGR} if lvl else set()
        overlay_mouse = {1000, mouse.SGR} if self.cfg.mouse else set()
        if fw:
            s = fw.term
            want = {m for m in SYNC_MODES if s.mode(m)}
            x, y = s.cursor
            cx, cy = min(x, s.columns - 1, f.w - 1), min(y - f.off, f.text_h - 1)
            if fw.copy:                           # copy mode: its cursor, always shown
                py = fw.copy.y + fw.scroll
                if 0 <= py < f.text_h:
                    cursor, show_cursor = (f.x + min(fw.copy.x, f.w - 1), f.y + py), True
            elif not fw.scroll and cy >= 0:       # scrolled back: no cursor in the history
                cursor, show_cursor = (f.x + cx, f.y + cy), not s.cursor_hidden
        overlay = c.mode in ("list", "help", "settings", "watch")
        if overlay:                               # it owns the screen: only its changed rows go out
            rows = (self.window_list(c) if c.mode == "list" else
                    self.watch_list(c) if c.mode == "watch" else
                    self.settings_screen(c) if c.mode == "settings" else self.help_screen(c))
            rows += self.status_line(c)
            body = self.differing(rows, [] if c.stale else c.panel or [])
            c.panel = rows
        else:
            if c.panel is not None:               # an overlay closed: bring back what it covered
                c.panel, c.stale = None, True
            bar = self.status_line(c) if c.stale or self.status_dirty else c.status
            if c.stale:
                body = body_full() + "".join(bar)
            else:
                body = body_dirty() + self.differing(bar, c.status)
        cur = ""
        if cursor and not overlay and cursor[0] < vc and cursor[1] < vr - self.status_h:
            cur = f"\x1b[{cursor[1] + 1};{cursor[0] + 1}H" + ("\x1b[?25h" if show_cursor else "")
        mw = overlay_mouse if overlay else want | mouse_want
        # Resets before sets. Mouse tracking 1000 / 1002 / 1003 is one setting in
        # xterm and the terminals that copy it (xterm.js, hterm: most phone apps):
        # resetting any of them turns tracking off, whichever is on. Going from 1002
        # to 1003 (a window whose app takes every motion, like Claude Code) as
        # "?1003h ?1002l" left the mouse off, and the terminal then turned a wheel
        # or a touch drag into arrow keys until the next attach.
        modes_s = "".join(f"\x1b[?{m}l" for m in sorted(c.modes - mw))
        modes_s += "".join(f"\x1b[?{m}h" for m in sorted(mw - c.modes))
        c.modes = mw
        still = not c.stale and cur == c.cursor
        c.stale, c.cursor = False, cur
        if not overlay:
            c.status = bar
        if still and not body and not modes_s:
            return                                # nothing it shows changed: leave the terminal be
        # ?7l: no autowrap in the client's terminal while attached (the client turns
        # it back on when it leaves). Every row is placed with CUP, so pys never
        # needs a wrap, and a row that runs one cell too wide (a character the
        # terminal draws wider than wcwidth says, like ⚠️) can't scroll the screen.
        frame = "\x1b[?2026h\x1b[?25l\x1b[?7l" + modes_s + body + cur + "\x1b[?2026l"
        c.writer.write(proto.pack(proto.DATA, 0, frame.encode()))

    @staticmethod
    def differing(rows: list[str], old: list[str]) -> str:
        """The rows (each with its place) that aren't what was sent there before."""
        return "".join(r for i, r in enumerate(rows) if i >= len(old) or old[i] != r)

    def broadcast_ctl(self, m: dict) -> None:
        for c in self.clients:
            if not c.writer.is_closing():
                c.writer.write(proto.pack_ctl(m))

    # ---- agent titles -----------------------------------------------------------
    def set_agent_title(self, w: Window, text: str | None, owner: int | None = None,
                        start: str | None = None) -> None:
        w.agent_title, w.owner, w.owner_start = text, owner, start
        self.save_state()
        self.changed()
        self.status_dirty = True
        self.schedule_render()

    async def owner_loop(self) -> None:
        """An agent title lives as long as its owner: an agent that exits without
        clearing its title doesn't leave it behind. Polled, as the owner is any process
        (not one of ours to wait on); a few stat reads every OWNER_EVERY seconds."""
        while True:
            await asyncio.sleep(OWNER_EVERY)
            for w in list(self.wins.values()):
                if w.owner is not None and platform.proc_start(w.owner) != w.owner_start:
                    log(f"window {w.wid}: owner {w.owner} gone, agent title dropped")
                    self.set_agent_title(w, None)
                for kind, s in list(w.statuses.items()):
                    if s.owner is not None and platform.proc_start(s.owner) != s.owner_start:
                        log(f"window {w.wid}: owner {s.owner} gone, status {kind} dropped")
                        self.set_status(w, kind, None)

    # ---- widgets --------------------------------------------------------------
    async def widget_loop(self, wd: cfgmod.Widget) -> None:
        while True:
            try:
                fw = self.focused_window()
                # the focused window: its folder, and its number and process for a widget
                # that looks deeper (py_screen.agents.widget.branch follows an agent in it)
                text = await wd.update({"cwd": fw.cwd() if fw else None,
                                        "wid": fw.wid if fw else None,
                                        "pid": fw.pid if fw else None})
            except Exception as e:  # a widget never takes the brain down
                text = f"!{type(e).__name__}"
            if text != wd.text:
                wd.text = text
                self.status_dirty = True
                if self.clients:
                    self.schedule_render()
            await asyncio.sleep(wd.every)

    async def update_loop(self) -> None:
        """With UPDATE_CHECK, look once a day for a newer pys, in a process of its own (the net
        never holds the brain up), and show ⇡ while there is one. Without it, contact nobody."""
        from . import update
        have: str | None = None
        while True:
            self.update_wake.clear()
            to = None
            if self.cfg.update_check:
                have = have or await asyncio.to_thread(update.running)
                if update.due():
                    try:
                        p = await asyncio.create_subprocess_exec(
                            *update.command("_update_look"),
                            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL)
                        await p.wait()
                    except OSError as e:
                        log(f"update look: {e}")
                newest = update.state().get("newest")
                to = newest if self.cfg.update_check and update.newer(newest, have) else None
            if to != self.update_to:
                self.update_to, self.status_dirty = to, True
                if self.clients:
                    self.schedule_render()
            try:
                await asyncio.wait_for(self.update_wake.wait(), UPDATE_EVERY)
            except asyncio.TimeoutError:
                pass

    async def caption_loop(self, cap) -> None:
        """CAPTION: one text per shown window, after its name on the caption line. Every
        `cap.every` seconds, the windows on screen only (a hidden one costs nothing), one at
        a time, each update bounded by CAPTION_TIMEOUT so a stuck one can't hold the rest."""
        while True:
            for wid in sorted(self.visible()):
                w = self.wins.get(wid)
                if w is None:
                    continue
                try:
                    text = await asyncio.wait_for(
                        cap.update({"cwd": w.cwd(), "wid": w.wid, "pid": w.pid}), CAPTION_TIMEOUT)
                    text = None if text is None else cfgmod.clean(str(text))
                except asyncio.TimeoutError:
                    text = w.info                 # keep the last one rather than flicker
                except Exception as e:            # a caption never takes the brain down
                    text = f"!{type(e).__name__}"
                if text != w.info and wid in self.wins:
                    w.info = text
                    if self.clients:
                        self.schedule_render()
            await asyncio.sleep(cap.every)

    # ---- clients ------------------------------------------------------------
    async def on_conn(self, r: asyncio.StreamReader, wr: asyncio.StreamWriter) -> None:
        try:
            kind, _, first = await proto.read_frame(r)
        except (asyncio.IncompleteReadError, ConnectionError):
            wr.close()
            return
        await self.ready.wait()
        assert isinstance(first, dict)
        if first.get("op") == "rpc":
            try:
                reply = await self.rpc(first, wr)
            except Exception as e:  # report, don't crash the brain
                reply = {"ok": False, "error": repr(e)}
            wr.write(proto.pack_ctl(reply))
            await wr.drain()
            wr.close()
            if first.get("cmd") == "reload":
                self.reload()
            return
        if first.get("op") == "attach":
            await self.client_loop(r, wr, first)

    def client_prefix(self, hello: dict) -> int:
        name = hello.get("prefix") or self.cfg.prefix
        if not name:
            name = "C-]" if hello.get("in_screen") else "C-a"
        try:
            return cfgmod.prefix_byte(name)
        except (IndexError, ValueError):
            return 0x01

    async def client_loop(self, r: asyncio.StreamReader, wr: asyncio.StreamWriter,
                          hello: dict) -> None:
        c = Client(wr, prefix=self.client_prefix(hello), cols=hello["cols"], rows=hello["rows"],
                   guest=bool(hello.get("guest")))
        self.use()                                # a new client starts from the lead's view
        c.view = deepcopy(self.v)
        self.clients.append(c)
        self.activate(c)
        self.layout.place(self.cols, self.rows - self.status_h)
        if not self.wins:
            w = await self.spawn(cwd=hello.get("cwd"))
            c.view.layout.focus.wid = w.wid
        self.relayout()
        reading: asyncio.Future | None = None
        try:
            while True:
                reading = asyncio.ensure_future(proto.read_frame(r))
                f = c.voice_filter
                if f.held or f.skipping:          # the rest of an answer, or it was a key
                    await asyncio.wait({reading},
                                       timeout=voice.UNFINISHED if f.inside else voice.ESC_HOLD)
                    if not reading.done() and (late := f.flush()):
                        await self.keys(c, late)
                kind, _, body = await reading
                if kind == proto.DATA:
                    if data := self.voice_keys(c, body):  # type: ignore[arg-type]
                        await self.keys(c, data)
                elif body.get("op") == "resize":  # type: ignore[union-attr]
                    c.cols, c.rows = body["cols"], body["rows"]  # type: ignore[index]
                    c.stale = True
                    self.activate(c)
                    self.use()
                    self.schedule_render()
                elif body.get("op") == "late_eof":  # type: ignore[union-attr]
                    self.late_eof(c, int(body.get("n", 1)))  # type: ignore[union-attr]
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            if reading is not None:
                reading.cancel()
            if c in self.clients:
                self.clients.remove(c)
                if not self.clients:              # the last one: its view stays for the next
                    self.home = c.view
                self.follow_latest()
            wr.close()

    def late_eof(self, c: Client, n: int) -> None:
        """The client dropped Ctrl-Ds that came as its terminal got the focus (client.LateEOF)."""
        now = time.monotonic()
        if now >= c.late_until:
            c.late = 0
            log(f"Ctrl-D dropped: the terminal had just got the focus (window {c.view.layout.focus.wid})")
        c.late += n
        c.late_until = now + LATE_SHOWN
        self.status_dirty = True
        self.schedule_render()
        asyncio.get_running_loop().call_later(LATE_SHOWN + 0.05, self.late_check)

    def late_check(self) -> None:
        self.status_dirty = True
        if self.clients:
            self.schedule_render()

    def to_window(self, w: Window, data: bytes) -> bool:
        """Input for w's program, the only way there: keys, clicks, a paste, `pys send`. A
        watch window takes none (False)."""
        if w.watching:
            return False
        self.to_keeper(proto.pack(proto.DATA, w.wid, data))
        return True

    def send_keys(self, data: bytes) -> None:
        if data and self.current is not None:
            w = self.wins.get(self.current)
            if w and w.scroll and not w.copy:     # typing goes back to live
                w.scroll = 0
                self.redraw.add(w.wid)
                self.schedule_render()
            if w and not self.to_window(w, data) and (c := self.typing or self.lead()):
                self.say(c, f"window {w.wid} is read only: it shows what {w.watching[0]} runs")

    async def keys(self, c: Client, data: bytes) -> None:
        if self.held_key(data):
            return
        self.last_key = time.monotonic()
        self.typing = c
        self.activate(c)          # first, so a click's coordinates are in c's layout
        try:
            if mouse.has_report(data):
                for part in mouse.split(data):
                    self.use(c)                   # an await before may have left another's
                    if isinstance(part, bytes):
                        await self.key_bytes(c, part)
                    else:
                        await self.on_mouse(c, part)
                return
            await self.key_bytes(c, data)
        finally:
            self.use()

    # ---- mouse --------------------------------------------------------------
    def to_pane(self, p: Pane, ev: mouse.Event) -> bool:
        """Give ev to p's app in p's coordinates, if the app takes that kind of event."""
        w = self.wins.get(p.wid) if p.wid is not None else None
        if not w or w.watching or not mouse.accepts(mouse.level(w.term.mode), ev):
            return False
        x = min(max(ev.x - p.x, 0), p.w - 1)
        y = min(max(ev.y - p.y, 0), p.text_h - 1) + p.off
        sgr = w.term.mode(mouse.SGR)
        self.to_window(w, mouse.encode(ev, x, y, sgr))
        return True

    def focus_pane(self, p: Pane) -> None:
        if p is self.layout.focus:
            return
        if p.wid is not None:
            self.select(p.wid)                    # also keeps "last" right
        else:
            self.layout.focus = p
            self.relayout()

    # ---- scrollback --------------------------------------------------------
    def settle(self, w: Window) -> None:
        """Keep a scrolled view on the rows it shows: rows pushed since it was placed
        raise scroll by as many. It goes live when the history it showed is gone (ED 3,
        a full ring) or the app went to the alternate screen, which has no history."""
        if w.copy:                                # frozen: scroll is the copy view's own
            w.copy.sync()
            return
        if not w.scroll:
            return
        t = w.term
        back = 0 if t.in_alt else min(w.scroll + t.pushed - w.seen, t.history)
        w.seen = t.pushed
        if back != w.scroll:
            w.scroll = back
            self.redraw.add(w.wid)

    def scroll(self, w: Window, d: int) -> bool:
        """Move w's view d rows back (d < 0: forward). False if it can't move."""
        self.settle(w)
        back = min(max(0, w.scroll + d), 0 if w.term.in_alt else w.term.history)
        if back == w.scroll:
            return False
        w.scroll, w.seen = back, w.term.pushed
        self.redraw.add(w.wid)
        self.schedule_render()
        return True

    def wheel(self, p: Pane, ev: mouse.Event) -> None:
        """The wheel over a pane whose app doesn't take the mouse: on the primary screen
        it scrolls the history (a touch drag arrives as wheel reports too); a
        full-screen app (less, man, vim without mouse=a) gets arrow keys, as
        terminals do for the alternate screen."""
        w = self.wins.get(p.wid) if p.wid is not None else None
        if not w or ev.button > 1 or ev.release:
            return
        up = ev.button == 0
        if not w.term.in_alt:
            self.scroll(w, WHEEL_LINES if up else -WHEEL_LINES)
            return
        app_keys = w.term.mode(1)      # DECCKM: the app wants ESC O A
        key = (b"\x1bO" if app_keys else b"\x1b[") + (b"A" if up else b"B")
        self.to_window(w, key * WHEEL_LINES)

    async def on_mouse(self, c: Client, ev: mouse.Event) -> None:
        if c.mode == "settings":                  # a click on a row changes it; off: close
            n = len(settings.ROWS)
            if ev.wheel and not ev.release:
                c.settings_idx = min(max(0, c.settings_idx + (1 if ev.button == 1 else -1)), n - 1)
            elif ev.press:
                i = ev.y - self.SETTINGS_TOP
                if 0 <= i < n:
                    c.settings_idx = i
                    key, fieldname = settings.ROWS[i][:2]
                    if d := self.settings_arrow(i, ev.x):    # − or +: one down or up
                        self.change_setting(c, i, settings.nudge(key, getattr(self.cfg, fieldname), d))
                    else:
                        self.change_setting(c, i)
                else:
                    c.mode = None
            self.schedule_render()
            return
        if c.mode == "watch":
            if ev.wheel:
                if not ev.release:
                    c.watch_idx += -1 if ev.button == 0 else 1
            elif ev.press:
                if 1 <= ev.y <= len(c.watch_rows):
                    await self.watch_open(c, ev.y - 1)
                else:
                    c.mode = None
            self.schedule_render()
            return
        if c.mode == "help":
            if ev.wheel:
                if not ev.release and self.help_pages(c) > 1:
                    c.help_page += 1 if ev.button == 1 else -1
                    self.schedule_render()
            elif ev.press:
                wid = c.help_hits.get((ev.y, ev.x // max(1, c.help_cw)))
                c.mode = None
                if wid is not None:
                    self.select(wid)
                self.schedule_render()
            return
        if c.mode == "list":
            if ev.wheel:
                d = -1 if ev.button == 0 else 1
                c.list_idx = min(max(0, c.list_idx + d), len(self.order) - 1)
            elif ev.press and 1 <= ev.y <= len(self.order):
                wid = self.order[ev.y - 1]
                btn = self.list_close_label(c, wid)
                if btn and ev.x >= c.cols - width(btn):   # its ✕: ask once, then close it
                    if c.list_close == wid:
                        log(f"✕ in the window list: kill window {wid}")
                        self.to_keeper(proto.pack_ctl({"op": "kill", "wid": wid}))
                        c.list_close = None
                    else:
                        c.list_close = wid
                else:
                    c.mode, c.list_close = None, None
                    self.select(wid)
            elif ev.press:
                c.list_close = None
            self.schedule_render()
            return
        if c.mode == "copy":                      # the wheel moves copy mode's cursor
            w = self.wins.get(c.copy_wid) if c.copy_wid is not None else None
            if w and w.copy and ev.wheel and ev.button <= 1 and not ev.release:
                self.copy_keys(c, w, (b"k" if ev.button == 0 else b"j") * WHEEL_LINES)
            return
        if c.mode:                                # rename / resize: keys only
            return
        if c.drag:                                # a border follows the pointer
            split, i = c.drag
            if ev.release:
                c.drag = None
                self.save_state()
            elif ev.motion:
                self.layout.drag(split, i, ev.x if split.vertical else ev.y)
                self.relayout()
            return
        if c.grab:                                # drag and release go where the press went
            if ev.release or (ev.motion and ev.button != 3):
                self.to_pane(c.grab, ev)
                if ev.release:
                    c.grab = None
                return
            c.grab = None
        top = self.rows - self.status_h           # the status line's first row
        p = self.layout.pane_at(ev.x, ev.y) if ev.y < top else None
        in_text = p is not None and ev.y < p.y + p.text_h
        if ev.wheel:
            if in_text and not self.to_pane(p, ev):
                self.wheel(p, ev)
            return
        if ev.motion:                             # no button held: focused app only
            if in_text and p is self.layout.focus:
                self.to_pane(p, ev)
            return
        if not ev.press:
            return
        if ev.y >= top:                           # the status line
            await self.status_click(c, ev, ev.y - top)
            return
        if p is not None:
            self.focus_pane(p)
            if in_text:
                if self.to_pane(p, ev):
                    c.grab = p
                return
        if ev.button == 0 and (b := self.layout.boundary_at(ev.x, ev.y)):
            c.drag = b

    async def status_click(self, c: Client, ev: mouse.Event, row: int) -> None:
        """A press on the status line, as a tab bar works in a GUI: + opens a new window
        (as prefix c does), ▾ the window list (as prefix "), ? the help (as prefix ?), ⊟ / ⊞
        hides the group lines and brings them back (as prefix g), a click on a window's tab
        selects it, a middle-click on it kills that window (as prefix X does for the one
        in front). A click on a status sign that is a button (the voice: mute, unmute) does
        that and stays in the window you are in, as in a browser."""
        tabs, labels, prow, _ = self.status_layout(self.status_right()[1], None, self.status_h)
        if row == prow and ev.x < 5 and ev.button == 0:   # " pys ": the settings
            self.open_settings(c)
            return
        for b, x in self.status_buttons(self.status_h):
            if row == prow and x <= ev.x < x + width(b):
                if ev.button == 0 and b == NEW_TAB:
                    w = await self.new_window_here()
                    self.select(w.wid)
                elif ev.button == 0 and b == LIST_TAB:
                    self.open_list(c)
                elif ev.button == 0 and b == HELP_TAB:
                    c.mode, c.help_page = "help", 0
                    self.schedule_render()
                elif ev.button == 0 and b in (HIDE_TAB, SHOW_TAB):
                    self.toggle_groups(c)
                elif ev.button == 0 and b == WATCH_TAB:
                    self.open_watch(c)
                elif ev.button == 0 and b == UPDATE_TAB:
                    from . import update                   # it asks there; the click
                    # itself installs nothing
                    w = await self.spawn(update.command("update", "--window"))
                    self.select(w.wid)
                return
        if self.folded and ev.button == 0 and any(      # " +4 ": the windows left out
                x <= ev.x < x + width(text) for text, _, x, _ in labels):
            self.open_list(c)
            return
        for wid, label, x, r in tabs:
            if r == row and x <= ev.x < x + width(label):
                if ev.button == 1:
                    log(f"middle-click on its tab: kill window {wid}")
                    self.to_keeper(proto.pack_ctl({"op": "kill", "wid": wid}))
                elif ((kind := self.tab_status(wid, ev.x - x)) is not None and ev.button == 0
                      and status.action(kind, self.wins[wid].statuses[kind])):
                    t = asyncio.get_running_loop().create_task(
                        self.status_action(c, self.wins[wid], kind))
                    self.action_tasks.add(t)      # asyncio keeps only a weak reference
                    t.add_done_callback(self.action_tasks.discard)
                else:
                    self.select(wid)
                return

    async def key_bytes(self, c: Client, data: bytes) -> None:
        if c.mode:
            await self.mode_keys(c, data)
            return
        # One keypress arrives as one read: ESC+digit is Alt-digit, ESC O Q is F2.
        if not c.armed and len(data) == 2 and data[0] == 0x1B and 0x30 <= data[1] <= 0x39:
            self.select(data[1] - 0x30)
            return
        if not c.armed and data in F2:
            self.open_list(c)
            return
        if not c.armed and data in ALT_TAB:
            self.step(1)
            return
        if not c.armed and data in ALT_SHIFT_TAB:
            self.step(-1)
            return
        fw = self.focused_window()
        if not c.armed and fw and data in (SHIFT_PGUP, SHIFT_PGDN):
            page = max(1, self.layout.focus.text_h // 2)
            if self.scroll(fw, page if data == SHIFT_PGUP else -page):
                return                            # else the app gets the key
        out = bytearray()
        for b in data:
            if c.armed:
                c.armed = False
                self.send_keys(bytes(out))
                out.clear()
                await self.command(c, b)
                if c.mode:                       # the rest of this read belongs to the mode
                    break
            elif b == c.prefix:
                c.armed = True
            else:
                out.append(b)
        self.send_keys(bytes(out))

    def inherit_group(self, w: Window, src: Window | None) -> None:
        """A window opened from another (prefix c, +, a split, a bound key, `pys new` typed
        in one) joins its product group: a member a release manager starts lands in its
        product."""
        if src is not None and src.group and w.group is None:
            self.set_group(w, src.group)

    def set_group(self, w: Window, g: str | None) -> None:
        w.group = g
        self.shrink_all()                         # the product lines may change
        self.schedule_render()
        self.save_state()

    async def new_window_here(self) -> Window:
        fw = self.focused_window()
        w = await self.spawn(cwd=fw.cwd() if fw else None)
        self.inherit_group(w, fw)
        return w

    async def split(self, vertical: bool, with_window: bool) -> None:
        fw = self.focused_window()
        cwd = fw.cwd() if fw else None
        self.layout.split(vertical, None)
        self.layout.place(self.cols, self.rows - self.status_h)
        if with_window:
            w = await self.spawn(cwd=cwd)
            self.inherit_group(w, fw)
            self.layout.focus.wid = w.wid
        self.relayout()

    async def command(self, c: Client, b: int) -> None:
        key = chr(b)
        if key in self.cfg.bind:
            title, argv = self.cfg.bind[key]
            fw = self.focused_window()
            w = await self.spawn(argv, cwd=fw.cwd() if fw else None)
            w.title = title
            self.inherit_group(w, fw)
            self.select(w.wid)
        elif b == c.prefix or key == " ":
            if self.last is not None:
                self.select(self.last)
        elif key == "a":
            self.send_keys(bytes([c.prefix]))
        elif key in ("c", "\x03"):
            w = await self.new_window_here()
            self.select(w.wid)
        elif key == "|":
            await self.split(True, True)
        elif key == "-":
            await self.split(False, True)
        elif key == "\\":
            await self.split(True, False)
        elif key == "_":
            await self.split(False, False)
        elif key in "hjkl":
            self.layout.move_focus(key)
            self.relayout()
        elif key == "x":
            if self.layout.remove(self.layout.focus):
                self.relayout()
        elif key == "X" and self.current is not None:
            self.to_keeper(proto.pack_ctl({"op": "kill", "wid": self.current}))
        elif key in ("[", "\x1b"):
            self.enter_copy(c)
        elif key == "]":
            self.paste()
        elif key == "r":
            c.mode = "resize"
            self.mark_all_stale()
        elif key == "=":
            self.layout.equalize()
            self.relayout()
        elif key in ('w', '"'):
            self.open_list(c)
        elif key == "o":
            self.open_settings(c)
        elif key == "?":
            c.mode, c.help_page = "help", 0
            self.schedule_render()
        elif key == ",":
            c.mode, c.buf = "rename", ""
            self.status_dirty = True
            self.schedule_render()
        elif key == "S":
            shown = self.cfg.show_widgets if self.widgets_shown is None else self.widgets_shown
            self.widgets_shown = not shown
            self.save_state()
            self.status_dirty = True
            self.schedule_render()
        elif key == "g":
            self.toggle_groups(c)
        elif key == "W":
            self.open_watch(c)
        elif key == "n":
            self.step(1)
        elif key == "!":
            if (wid := self.next_attn()) is not None:
                self.select(wid)
        elif key == "v":
            if (wid := self.next_playing()) is not None:
                self.select(wid)
            else:
                self.say(c, "no window's voice is playing")
        elif key == "p":
            self.step(-1)
        elif key.isdigit():
            self.select(int(key))
        elif key == "d":
            self.send_progress(c, (0, 0))         # no bar left behind in its terminal
            c.writer.write(proto.pack_ctl({"op": "detached"}))
            c.writer.close()
        elif key == "\x0c":
            self.mark_all_stale()
        elif key == "R":
            self.reload()
        elif key == "Q":
            if not await self.before_end():
                return
            self.broadcast_ctl({"op": "bye"})
            self.to_keeper(proto.pack_ctl({"op": "shutdown"}))
            self.state_path.unlink(missing_ok=True)
            self.quit(0)

    def open_list(self, c: Client) -> None:
        c.mode, c.list_close = "list", None
        c.list_idx = self.order.index(self.current) if self.current in self.order else 0
        self.schedule_render()

    # ---- copy mode ---------------------------------------------------------------
    def enter_copy(self, c: Client) -> None:
        w, p = self.focused_window(), self.layout.focus
        if not w:
            return
        if w.copy is None:
            self.settle(w)
            x, y = w.term.cursor
            if w.scroll:                          # scrolled back: start on the view's last row
                x, y = 0, p.text_h - 1 - w.scroll
            w.copy = Copy(w.term, min(y, w.term.lines - 1), x)
            w.seen = w.term.pushed
        c.mode, c.copy_wid = "copy", w.wid
        self.redraw.add(w.wid)
        self.status_dirty = True
        self.schedule_render()

    def leave_copy(self, c: Client, w: Window | None) -> None:
        c.mode, c.copy_wid = None, None
        if w:
            w.copy, w.scroll = None, 0
            self.redraw.add(w.wid)
        self.status_dirty = True
        self.schedule_render()

    def copy_keys(self, c: Client, w: Window, data: bytes) -> None:
        p = self.layout.pane_of(w.wid)
        if not p or not w.copy:                   # the window left the screen
            self.leave_copy(c, w)
            return
        self.settle(w)
        what, text = w.copy.keys(data, max(1, p.text_h - 1))
        if what:
            if what == "copy":
                self.copied(text.encode())
            self.leave_copy(c, w)
            return
        w.scroll, w.seen = w.copy.follow(w.scroll, p.text_h), w.term.pushed
        self.redraw.add(w.wid)
        self.status_dirty = True
        self.schedule_render()

    def copied(self, data: bytes) -> None:
        """Copy mode or an app copied. Keep it for prefix ], and hand it to every client's
        terminal as OSC 52, which terminals that allow it (kitty, ghostty, WezTerm, iTerm2,
        Windows Terminal, foot) put on the system clipboard; others ignore it."""
        self.paste_buf = data.decode(errors="replace")
        osc = b"\x1b]52;c;" + base64.b64encode(data) + b"\x07"
        for c in self.clients:
            if not c.writer.is_closing():
                c.writer.write(proto.pack(proto.DATA, 0, osc))

    def paste(self) -> None:
        w = self.focused_window()
        if not w or not self.paste_buf:
            return
        data = self.paste_buf.replace("\r\n", "\r").replace("\n", "\r").encode()
        if w.term.mode(2004):                     # the app asked for bracketed paste
            data = b"\x1b[200~" + data + b"\x1b[201~"
        self.send_keys(data)

    async def mode_keys(self, c: Client, data: bytes) -> None:
        if c.mode == "copy":
            w = self.wins.get(c.copy_wid) if c.copy_wid is not None else None
            if not w or not w.copy or data == bytes([c.prefix]):
                self.leave_copy(c, w)
            else:
                self.copy_keys(c, w, data)
            return
        if c.mode == "settings":                 # ↑↓ pick, Enter / Space change, q closes
            n = len(settings.ROWS)
            if data in UP:
                c.settings_idx = max(0, c.settings_idx - 1)
            elif data in DOWN:
                c.settings_idx = min(n - 1, c.settings_idx + 1)
            elif data in (b"\r", b"\n", b" "):
                self.change_setting(c, c.settings_idx)
            elif data in LESS or data in MORE:
                key, fieldname = settings.ROWS[c.settings_idx][:2]
                self.change_setting(c, c.settings_idx, settings.nudge(
                    key, getattr(self.cfg, fieldname), -1 if data in LESS else 1))
            elif (len(data) == 1 and data.isdigit()
                  and settings.numeric(key := settings.ROWS[c.settings_idx][0])):
                values = settings.ROWS[c.settings_idx][3]
                if int(data) in values:
                    self.change_setting(c, c.settings_idx, int(data))
                else:
                    c.settings_msg = (f"{key}: {min(values)} to {max(values)} here; "
                                      "more in config.py")
            elif data in (b"\x1b", b"q", bytes([c.prefix])):
                c.mode = None
            self.schedule_render()
            return
        if c.mode == "watch":
            if data in UP:
                c.watch_idx = max(0, c.watch_idx - 1)
            elif data in DOWN:
                c.watch_idx += 1                  # watch_list keeps it in range
            elif data in (b"\r", b"\n"):
                await self.watch_open(c, c.watch_idx)
            elif data in (b"\x1b", b"q", bytes([c.prefix])):
                c.mode = None
            self.schedule_render()
            return
        if c.mode == "help":                     # Space pages; a digit selects; others close
            if data in (b" ", *DOWN) and self.help_pages(c) > 1:
                c.help_page += 1
            elif data in UP and self.help_pages(c) > 1:
                c.help_page -= 1
            else:
                c.mode = None
                if len(data) == 1 and chr(data[0]).isdigit():
                    self.select(data[0] - 0x30)
        elif c.mode == "list":
            c.list_close = None                   # a key cancels a "close? ✕"
            if data in UP:
                c.list_idx = max(0, c.list_idx - 1)
            elif data in DOWN:
                c.list_idx = min(len(self.order) - 1, c.list_idx + 1)
            elif data in (b"\r", b"\n") and self.order:
                c.mode = None
                self.select(self.order[c.list_idx])
            elif len(data) == 1 and chr(data[0]).isdigit():
                c.mode = None
                self.select(data[0] - 0x30)
            elif data in (b"\x1b", b"q", bytes([c.prefix])):
                c.mode = None
        elif c.mode == "rename":
            if data == b"\x1b":                   # a lone Esc cancels; Esc sequences don't
                c.mode = None
            for ch in data.decode(errors="ignore"):  # a paste or fast typing: one read
                if c.mode != "rename":
                    break
                if ch in "\r\n":
                    fw = self.focused_window()
                    if fw:
                        fw.title = c.buf or None
                        self.changed()
                    c.mode = None
                    self.save_state()
                elif ch in "\x7f\x08":
                    c.buf = c.buf[:-1]
                elif ch == "\x15":
                    c.buf = ""
                elif ch.isprintable():
                    c.buf += ch
            self.status_dirty = True
        elif c.mode == "resize":
            key = data.decode(errors="ignore")
            if key in ("h", "l"):
                self.layout.resize(True, -5 if key == "h" else 5)
                self.relayout()
            elif key in ("j", "k"):
                self.layout.resize(False, 3 if key == "j" else -3)
                self.relayout()
            elif key == "=":
                self.layout.equalize()
                self.relayout()
            else:
                c.mode = None
            self.status_dirty = True
        self.schedule_render()

    def reload(self) -> None:
        log("reload")
        self.save_state()
        self.broadcast_ctl({"op": "reloading"})
        self.quit(proto.RELOAD_EXIT)

    # ---- RPC ----------------------------------------------------------------
    async def rpc(self, m: dict, wr: asyncio.StreamWriter | None = None) -> dict:
        self.use()                                # a command from outside: the lead's view
        cmd = m.get("cmd")
        if cmd == "ls":
            return {"ok": True, "pid": os.getpid(), "current": self.current,
                    "clients": len(self.clients), "size": [self.cols, self.rows],
                    "client_sizes": [[c.cols, c.rows] for c in self.clients],
                    "client_views": [{"cols": c.cols, "rows": c.rows, "guest": c.guest,
                                      "current": c.view.layout.focus.wid,
                                      "status_rows": c.view.status_h,
                                      "lead": c is self.lead()} for c in self.clients],
                    "windows": [{"wid": w.wid, "pid": w.pid, "name": w.name,
                                 "title": w.title, "agent_title": w.agent_title,
                                 "agent_owner": w.owner,
                                 "app_title": w.term.title or None,
                                 "cmd": w.cmd, "cwd": w.cwd(),
                                 "pending": len(w.pending), "alt": w.term.in_alt,
                                 "mouse": mouse.level(w.term.mode), "scroll": w.scroll,
                                 "history": w.term.history, "copy": w.copy is not None,
                                 "attn": w.attn, "attn_why": w.attn_why or None,
                                 "attn_at": w.attn_at or None, "group": w.group,
                                 "watching": ":".join(w.watching) if w.watching else None,
                                 "progress": list(w.progress) if w.progress else None,
                                 "status": {k: s.state for k, s in w.statuses.items()},
                                 "voice": {"allowed": self.voice_allowed(w), "ask": w.voice_ask},
                                 "size": [w.term.columns, w.term.lines]}
                                for w in (self.wins[i] for i in self.order)],
                    "panes": [{"wid": p.wid, "x": p.x, "y": p.y, "w": p.w, "h": p.h,
                               "focus": p is self.layout.focus} for p in self.layout.panes()]}
        if cmd == "send":
            w = self.wins.get(m["wid"])
            if w and not self.to_window(w, m["text"].encode()):
                return {"ok": False, "error": f"window {w.wid} is read only: it shows what "
                        f"{w.watching[0]} runs"}
            return {"ok": True}
        if cmd == "title":
            w = self.wins.get(m.get("wid"))
            if w is None:
                return {"ok": False, "error": f"no window {m.get('wid')}"}
            if "text" in m:                       # absent: only read it; None: clear it
                text = " ".join((m["text"] or "").split())   # one line, no tabs
                text = "".join(ch for ch in text if ch.isprintable())[:TITLE_MAX]
                owner = m.get("owner") if text else None
                start = None if owner is None else platform.proc_start(owner)
                if owner is not None and start is None:
                    return {"ok": False, "error": f"no process {owner}"}
                self.set_agent_title(w, text or None, owner, start)
            return {"ok": True, "wid": w.wid, "agent_title": w.agent_title,
                    "agent_owner": w.owner, "title": w.title, "name": w.name}
        if cmd == "group":
            w = self.wins.get(m.get("wid"))
            if w is None:
                return {"ok": False, "error": f"no window {m.get('wid')}"}
            if "group" in m:                      # absent: only read it; None: clear it
                g = m["group"]
                if g is not None and not GROUP_RE.fullmatch(g):
                    return {"ok": False, "error": f"group {g!r}: letters, digits, . _ -, "
                            f"at most {GROUP_MAX}"}
                if g != w.group:
                    w.group = g
                    self.shrink_all()             # the lines may change
                    self.schedule_render()
                    self.save_state()
                    self.changed()
            return {"ok": True, "wid": w.wid, "group": w.group,
                    "groups": {g: [x.wid for x in self.wins.values() if x.group == g]
                               for g in self.groups()}}
        if cmd == "voice":
            w = self.wins.get(m.get("wid"))
            if w is None:
                return {"ok": False, "error": f"no window {m.get('wid')}"}
            if "allow" in m:                      # absent: only read it
                w.voice_ok = m["allow"] is True
                self.save_state()
            return {"ok": True, "wid": w.wid, "allowed": self.voice_allowed(w)}
        if cmd == "status":
            w = self.wins.get(m.get("wid"))
            if w is None:
                return {"ok": False, "error": f"no window {m.get('wid')}"}
            kind, owner = m.get("kind"), m.get("owner")
            if kind is not None and not (isinstance(kind, str) and status.WORD.fullmatch(kind)):
                return {"ok": False, "error": f"kind {kind!r}: a-z 0-9 -, at most 16"}
            if kind is not None and "state" in m:  # absent: only read it; None: clear it
                state, sid, start = m["state"], m.get("id"), None
                if state is None:                 # with an owner: only that one's own
                    old = w.statuses.get(kind)
                    if old and (owner is None or old.owner == owner):
                        self.set_status(w, kind, None)
                else:
                    if not (isinstance(state, str) and status.WORD.fullmatch(state)):
                        return {"ok": False, "error": f"state {state!r}: a-z 0-9 -, at most 16"}
                    if sid is not None and not (isinstance(sid, str) and status.ID.fullmatch(sid)):
                        return {"ok": False, "error": f"id {sid!r}: letters, digits, . _ -, "
                                "at most 100"}
                    if owner is not None and (start := platform.proc_start(owner)) is None:
                        return {"ok": False, "error": f"no process {owner}"}
                    if kind not in w.statuses and len(w.statuses) >= status.KINDS_MAX:
                        return {"ok": False, "error": f"at most {status.KINDS_MAX} statuses"}
                    self.set_status(w, kind, status.Status(state, sid, owner, start))
            return {"ok": True, "wid": w.wid,
                    "status": {k: s.state for k, s in w.statuses.items()}}
        if cmd == "attn":
            w = self.wins.get(m.get("wid"))
            if w is None:
                return {"ok": False, "error": f"no window {m.get('wid')}"}
            agent = m.get("agent")                # an agent's hook: it reports for w now
            if isinstance(agent, int) and (start := platform.proc_start(agent)) is not None \
                    and w.reporter != (agent, start):
                w.reporter = (agent, start)
                self.save_state()
            if "level" in m:                      # absent: only read it; None: clear it
                level = m["level"]
                if level is not None and level not in ATTN_LEVELS:
                    return {"ok": False, "error": f"level {level!r}: one of {ATTN_LEVELS}"}
                why = " ".join(str(m.get("why") or "").split())
                why = "".join(ch for ch in why if ch.isprintable())[:ATTN_WHY_MAX]
                self.attend(w, level, why or level or "")
            return {"ok": True, "wid": w.wid, "attn": w.attn, "attn_why": w.attn_why or None,
                    "focused": w.wid == self.current and bool(self.clients)}
        if cmd == "capture":
            w = self.wins[m.get("wid", self.current)]
            self.parse_all(w)
            t = w.term
            history = [re.sub(r"\x1b\[[0-9;]*m", "", t.row(y, t.columns))
                       for y in range(-t.history, 0)] if m.get("history") else None
            return {"ok": True, "lines": t.display, "cursor": list(t.cursor),
                    "engine": t.engine, "history": history, "scroll": w.scroll}
        if cmd == "new":
            env = m.get("env") or None
            if env is not None and not (isinstance(env, dict) and all(
                    isinstance(k, str) and isinstance(v, str) and k and "=" not in k
                    for k, v in env.items())):
                return {"ok": False, "error": "env: a {name: value} of strings, no \"=\" in a name"}
            g, src = m.get("group"), m.get("from")   # group given: that one ("" none);
            if g is not None and not (isinstance(g, str) and (g == "" or GROUP_RE.fullmatch(g))):
                return {"ok": False, "error": f"group {g!r}: letters, digits, . _ -, "
                        f"at most {GROUP_MAX}"}   # else the group of the window it was typed in
            if src is not None and not isinstance(src, int):
                return {"ok": False, "error": f"from {src!r}: a window number"}
            w = await self.spawn(m.get("argv"), m.get("cwd"), env=env)
            if g:
                self.set_group(w, g)
            elif g is None:
                self.inherit_group(w, self.wins.get(src) if src is not None else None)
            if m.get("select"):
                self.select(w.wid)
            return {"ok": True, "wid": w.wid, "pid": w.pid}
        if cmd == "select":
            self.select(m["wid"])
            return {"ok": True}
        if cmd == "reload":
            return {"ok": True}
        if cmd == "kill":
            if self.cfg.on_change and not self.ending and wr is not None:
                # `pys kill` waits for the hook too: tell it how long, so it doesn't time out
                wr.write(proto.pack_ctl({"op": "wait", "for": self.cfg.kill_hook_timeout}))
            if not await self.before_end():
                return {"ok": True}               # another kill is ending it already
            self.broadcast_ctl({"op": "bye"})
            # The keeper SIGTERMs the brain as soon as it reads "shutdown". Send it on the
            # next loop turn: on_conn writes this reply in the current one, so the reply
            # is already in the socket and `pys kill` doesn't fail with 0 bytes read.
            shutdown = proto.pack_ctl({"op": "shutdown"})
            asyncio.get_running_loop().call_soon(self.to_keeper, shutdown)
            self.state_path.unlink(missing_ok=True)
            self.quit(0)
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd!r}"}

    # ---- what the windows were: ON_CHANGE and the server record ----------------
    def changed(self) -> None:
        """A window came or went, a title changed, a brain started: in CHANGE_DELAY,
        write the server record and run ON_CHANGE. The first change of a burst starts
        the wait; the others ride along."""
        if self.ending or self.change_handle is not None:
            return
        self.change_handle = asyncio.get_running_loop().call_later(
            CHANGE_DELAY, self.on_changed)

    def on_changed(self) -> None:
        self.change_handle = None
        self.write_record()
        if not self.cfg.on_change:
            return
        if self.hook_task and not self.hook_task.done():
            self.hook_again = True                # never two at once: once more after it
            return
        self.hook_task = asyncio.get_running_loop().create_task(self.hook_loop())

    async def hook_loop(self) -> None:
        while True:
            self.hook_again = False
            await self.run_hook("change", HOOK_TIMEOUT)
            if not self.hook_again or self.ending:
                return

    async def run_hook(self, event: str, timeout: float) -> None:
        """Run ON_CHANGE once, without waiting on it in the loop. Its output goes where
        the brain's does, the server log. PYS_DIR lets a `pys` inside it reach us."""
        env = proto.utf8_env(dict(os.environ, PYS_EVENT=event, PYS_DIR=str(proto.runtime_dir())))
        argv = cfgmod.command(self.cfg.on_change or [])   # as `pys doctor` shows it
        try:
            p = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.DEVNULL, env=env)
        except OSError as e:
            log(f"ON_CHANGE ({event}):", e)
            return
        try:
            code = await asyncio.wait_for(p.wait(), timeout)
        except asyncio.TimeoutError:
            log(f"ON_CHANGE ({event}) still running after {timeout:.1f} s; killed")
            p.kill()
            await p.wait()
            return
        except asyncio.CancelledError:
            p.kill()
            raise
        if code:
            log(f"ON_CHANGE ({event}) exited {code}")

    async def before_end(self) -> bool:
        """pys kill / prefix Q, before the keeper ends every window: write the record and
        run ON_CHANGE with PYS_EVENT=kill while they all still run, for at most
        KILL_HOOK_TIMEOUT. False if an end is under way already."""
        v = self.v                                # another client may run meanwhile
        try:
            return await self._before_end()
        finally:
            self.v = v

    async def _before_end(self) -> bool:
        if self.ending:
            return False
        self.ending = True
        if self.change_handle:
            self.change_handle.cancel()
            self.change_handle = None
        self.write_record(ended=True)
        if not self.cfg.on_change:
            return True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.cfg.kill_hook_timeout
        if self.hook_task and not self.hook_task.done():   # a change run: let it finish
            await asyncio.wait({self.hook_task}, timeout=self.cfg.kill_hook_timeout)
            self.hook_task.cancel()
            await asyncio.wait({self.hook_task})
        log("ON_CHANGE before the kill")
        await self.run_hook("kill", max(0.0, deadline - loop.time()))
        return True

    def record_path(self) -> Path:
        """$XDG_STATE_HOME/pys/servers/<start>-<keeper pid>.json: one file per server life,
        a second session's (PYS_DIR) too: the runtime dir is gone at the next boot, this
        isn't. Tests point XDG_STATE_HOME at their own dir."""
        base = Path(os.environ.get("XDG_STATE_HOME")
                    or os.path.expanduser("~/.local/state")) / "pys"
        start = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.server["started"]))
        return base / "servers" / f"{start}-{self.server['pid']}.json"

    def write_record(self, ended: bool = False) -> None:
        """What each window is (command, folder, titles), in a file that outlives the
        server: layout.json goes with a kill, this never does. Rewritten whole on each
        change (tmp + replace, so a reader never sees half of it)."""
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t))
        now = time.time()
        rec = {"pid": self.server["pid"], "brain_pid": os.getpid(),
               "dir": str(proto.runtime_dir()),
               "started": stamp(self.server["started"]), "updated": stamp(now),
               "ended": stamp(now) if ended else None,
               "windows": [{"wid": w.wid, "pid": w.pid, "cmd": w.cmd, "cwd": w.cwd(),
                            "name": w.name, "title": w.title, "agent_title": w.agent_title,
                            "agent_owner": w.owner, "group": w.group}
                           for w in (self.wins[i] for i in self.order)]}
        path = self.record_path()
        tmp = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(rec, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:                      # a full disk must not stop the brain
            log("server record:", e)

    # ---- lifecycle ----------------------------------------------------------
    def quit(self, code: int) -> None:
        self.exit_code = code
        self.done.set()

    def crash(self, what: str, exc: BaseException) -> None:
        """A core task or callback failed: its work is half done (bytes taken off a
        window's queue and not parsed, a frame half sent). Carrying on would leave a
        brain that looks alive and does nothing, so log it and exit; the keeper starts
        a new brain, which gets every window back from the keeper's replay."""
        log(what, "failed:\n" + "".join(traceback.format_exception(exc)).rstrip())
        self.quit(1)

    def on_loop_error(self, loop: asyncio.AbstractEventLoop, ctx: dict) -> None:
        exc = ctx.get("exception")
        if exc is not None and "handle" in ctx:   # a callback: parse_step, render
            self.crash(f"callback {ctx['handle']}", exc)
        else:
            loop.default_exception_handler(ctx)

    async def main(self) -> int:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(self.on_loop_error)
        keeper_task = loop.create_task(self.keeper_loop())
        keeper_task.add_done_callback(
            lambda t: t.cancelled() or t.exception() is None
            or self.crash("keeper loop", t.exception()))  # type: ignore[arg-type]
        server = await platform.serve(proto.brain_sock(), self.on_conn, limit=1 << 20)
        widget_tasks = [loop.create_task(self.widget_loop(wd)) for wd in self.cfg.widgets]
        widget_tasks.append(loop.create_task(self.owner_loop()))
        widget_tasks.append(loop.create_task(self.update_loop()))
        if self.cfg.caption is not None:
            widget_tasks.append(loop.create_task(self.caption_loop(self.cfg.caption)))
        log("up, pid", os.getpid())
        await self.done.wait()
        server.close()
        for t in widget_tasks:
            t.cancel()
        for c in self.clients:                      # flush "bye"/"reloading" to clients
            try:
                await asyncio.wait_for(c.writer.drain(), 0.5)
            except (asyncio.TimeoutError, ConnectionError):
                pass
        if self.keeper_w:
            try:
                await asyncio.wait_for(self.keeper_w.drain(), 0.5)
            except (asyncio.TimeoutError, ConnectionError):
                pass
        keeper_task.cancel()
        return self.exit_code


def main() -> None:
    sys.exit(asyncio.run(Brain().main()))
