---
name: pys-attach
description: Move a Claude Code session that was started outside pys (py-screen) into a pys window, with its conversation, folder and flags - for the claude you are, or another one by name or pid. Use when the user started Claude Code in a plain terminal by accident and wants it in pys - "attach to pys", "move this session into pys", "I forgot to start pys", "detach and reattach this in pys", "put this claude in a window". Not for windows lost when pys died (pys-restore).
---

# pys-attach: a claude outside pys goes on in a window

A running program can't change its terminal. Its session can: the conversation is on disk,
and `claude --resume <id>` opens it again. Two claudes must never run on one session, so the
old one ends first. pys opens a window that waits for that, then resumes the session there.

1. `$PYS_WINDOW` set? You are in pys already: say which window, and stop.
2. Finish or stop what you run in the background first (shells, subagents, monitors): it ends
   with this process and the resumed session does not get it back. Tell the user what would be
   lost, and wait if it matters.
3. Run it (the product's group when you know it, see `pys group --list`):

   ```bash
   pys-agents attach                       # the claude you are
   pys-agents attach --group product-a     # its window in that group
   pys-agents attach <pid|session name>    # another one, named by the user
   ```

   It starts pys if it isn't running, opens the window and prints its number. Running it
   again is safe: it finds the window that waits already.
4. Tell the user the one step that is theirs, as your last words: **type `/exit` here** (or
   close this terminal), and the session goes on in window N; `pys attach` shows it. An unsent
   draft in the input line is lost. You can't exit for them, and never kill the process.
5. In the window, the session is the same one with its first command's flags. Name the window
   then: `pys title --agent "<your name> <what you work on>"`.

Changed their mind? Ctrl-C in the waiting window leaves a plain shell there and the claude
where it was. A session with no terminal (a background or SDK one) is refused.
