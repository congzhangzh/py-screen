"""Ctrl-C in a window interrupts the program that runs there, and its shell lives on. On
Windows it did not: the keeper ran with Ctrl-C ignored, a flag every child inherits, so no
window's program ever got it. Through the RPC commands only, so it runs on every system."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from stopper import stop_keepers

WIN = sys.platform == "win32"
PROG = """import time
print("prog-" + "ready", flush=True)
try:
    time.sleep(60)
    print("prog-" + "slept", flush=True)
except KeyboardInterrupt:
    print("prog-" + "interrupted", flush=True)
"""


def test_ctrl_c_interrupts_the_program(tmp_path: Path) -> None:
    run_dir = Path(tempfile.mkdtemp(prefix="pys-", dir=None if WIN else "/tmp"))
    env = dict(os.environ, PYS_DIR=str(run_dir), PYS_CONFIG=str(tmp_path / "none.py"),
               XDG_STATE_HOME=str(tmp_path / "state"))
    for k in ("PYS_WINDOW", "PYS_SESSION"):
        env.pop(k, None)
    if not WIN:
        env.update(SHELL="/bin/sh", PS1="$ ")
    (tmp_path / "prog.py").write_text(PROG, encoding="utf-8")

    def pys(*args: str) -> str:
        return subprocess.run([sys.executable, "-m", "py_screen", *args], env=env, cwd=tmp_path,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30).stdout

    def shows(wid: str, want: str, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while want not in (text := pys("capture", wid)):
            assert time.monotonic() < deadline, f"no {want!r} on the screen:\n{text}"
            time.sleep(0.1)

    try:
        wid = str(json.loads(pys("new", "--select"))["wid"])
        shows(wid, ">" if WIN else "$", 20)
        pys("send", wid, f'"{sys.executable}" prog.py', "--enter")
        shows(wid, "prog-ready", 20)
        pys("send", wid, "\x03")
        shows(wid, "prog-interrupted", 10)
        pys("send", wid, "echo shell-%OS%" if WIN else "echo shell-$((6*7))", "--enter")
        shows(wid, "shell-Windows_NT" if WIN else "shell-42", 10)
    finally:
        pys("kill")
        time.sleep(0.3)
        stop_keepers(run_dir, tmp_path / "state")
        shutil.rmtree(run_dir, ignore_errors=True)
