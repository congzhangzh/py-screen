"""`pys update` (update.py): nothing is installed that isn't proved to be ours, nothing without a
yes, and pys contacts nobody by itself unless UPDATE_CHECK is on. No test reads the network."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import subprocess
import sys
import time
import zipfile
from types import SimpleNamespace

import pytest

from harness import PYS, Session, Term
from py_screen import brain, update

posix = pytest.mark.skipif(sys.platform == "win32", reason="the pty harness is POSIX-only")
OURS = {"kind": "GitHub", "repository": update.REPO, "workflow": update.WORKFLOW}
OLD, NEW = "20990101.9", "20990101.10"
WHEEL = f"py_screen-{NEW}-cp314-cp314-manylinux_2_28_x86_64.whl"


def provenance(publisher=OURS, attestations=({"x": 1},)) -> bytes:
    return json.dumps({"attestation_bundles": [
        {"publisher": publisher, "attestations": list(attestations)}]}).encode()


@pytest.fixture
def pypi(tmp_path, monkeypatch):
    """A PyPI of our own, an installed OLD, and a uv that notes its calls. Change .prov, .wheel,
    .verify or .installed to break one thing."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    files = {"py_screen/__init__.py": b"new", "py_screen/brain.py": b"brain"}
    info = f"py_screen-{NEW}.dist-info"
    whl = tmp_path / WHEEL
    with zipfile.ZipFile(whl, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
        z.writestr(f"{info}/RECORD", "".join(f"{n},sha256={update._b64(d)},{len(d)}\n"
                                             for n, d in files.items()) + f"{info}/RECORD,,\n")
    site = tmp_path / "tools/py-screen/lib/site-packages"
    (site / "py_screen").mkdir(parents=True)
    f = SimpleNamespace(prov=provenance(), wheel=whl.read_bytes(), verify=0, installed=dict(files),
                        calls=[], site=site, listed=hashlib.sha256(whl.read_bytes()).hexdigest())

    def get(url, accept="*/*", limit=0):
        if url == update.INDEX:
            entry = {"url": f"https://files.pythonhosted.org/{WHEEL}", "hashes": {"sha256": f.listed}}
            return json.dumps({"files": [
                {"filename": WHEEL, **entry},
                {"filename": WHEEL.replace(NEW, OLD), **entry},
                {"filename": WHEEL.replace(NEW, "20990101.11"), "yanked": "bad", **entry},
                {"filename": f"py_screen-{NEW}.tar.gz", **entry}]}).encode()
        if url.endswith("/provenance"):
            return f.prov
        if url.startswith("https://files."):
            return f.wheel
        raise update.Problem("not in this test")

    def uv(*args, env=None, limit=0):
        f.calls.append(args)
        if args[:2] == ("tool", "install"):
            assert env["UV_TOOL_DIR"] and limit > 600
            for n, d in f.installed.items():
                (site / n).write_bytes(d)
            (site / info).mkdir(exist_ok=True)
            (site / info / "RECORD").write_text("".join(f"{n},,\n" for n in f.installed),
                                                encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, f.verify, "no", "")

    monkeypatch.setattr(update, "get", get)
    monkeypatch.setattr(update, "uv", uv)
    monkeypatch.setattr(update, "by_hand", lambda: None)
    monkeypatch.setattr(update, "running", lambda: OLD)
    monkeypatch.setattr(update, "tags", lambda: update.file_tags(WHEEL))
    monkeypatch.setattr(update.importlib.metadata, "version", lambda _name: NEW)
    monkeypatch.setattr(update, "__file__", str(site / "py_screen/update.py"))
    return f


def installs(f) -> list[str]:
    return [a[-1] for a in f.calls if a[:2] == ("tool", "install")]


@pytest.mark.parametrize("body, packed, limit, want", [
    (b"plain", False, 99, b"plain"), (b"small", True, 99, b"small"),
    (b"0" * 10_000, True, 99, "larger than expected"),                # small on the line, big here
    (b"0" * 100, False, 99, "larger than expected"), (None, False, 99, "timed out")])
def test_reading_the_net(monkeypatch, body, packed, limit, want) -> None:
    tries = []

    def urlopen(req, timeout):
        tries.append(req.full_url)
        if body is None or len(tries) == 1:                          # the first try always fails
            raise TimeoutError("timed out")
        r = io.BytesIO(gzip.compress(body) if packed else body)
        r.url, r.headers = req.full_url, {"Content-Encoding": "gzip"} if packed else {}
        return r

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    if isinstance(want, bytes):
        assert update.get("https://pypi.org/x", limit=limit) == want
    else:
        with pytest.raises(update.Problem, match=want):
            update.get("https://pypi.org/x", limit=limit)
    assert len(tries) == 2


def test_the_order_of_releases() -> None:
    assert update.newer("20261224.10", "20261224.9") and update.newer("20270101.1", "20261224.10")
    assert not update.newer("20261224.1", "20261224.1")
    for odd in (None, "", "1.0", "20261224.1rc1", "20261224.1; x", "20261224.1\n"):
        assert update.key(odd) is None and not update.newer(odd, "20261224.1")


def test_a_yes_installs_what_was_checked(pypi) -> None:
    assert update.main(yes=True) == 0
    assert pypi.calls[0][:3] == ("tool", "run", update.VERIFIER)     # first the proof
    assert installs(pypi) == [f"py-screen>={NEW}"]                   # and no pin
    assert update.state()["back"] == OLD
    assert update.state()["newest"] == NEW                           # not the yanked 11


@pytest.mark.parametrize("broken", [
    dict(prov=b'{"attestation_bundles": []}'),                       # PyPA's tool says OK to
    dict(prov=provenance(attestations=())),                          # these two
    dict(prov=provenance(dict(OURS, repository="someone/py-screen"))),
    dict(prov=provenance(dict(OURS, workflow="other.yml"))),
    dict(prov=b"not json"), dict(prov=b"[]"),
    dict(wheel=b"another file"), dict(verify=1)])
def test_any_doubt_installs_nothing(pypi, capsys, broken) -> None:
    vars(pypi).update(broken)
    assert update.main(yes=True) == 1
    assert installs(pypi) == [] and "back" not in update.state()
    assert capsys.readouterr().err.startswith("pys update: ")


@pytest.mark.parametrize("name", ["py_screen/brain.py", "py_screen/more.py", "more.pth"])
def test_what_uv_installed_is_compared(pypi, capsys, name) -> None:
    """Another content, or a file the checked package doesn't have: the old one goes back."""
    pypi.installed[name] = b"not ours"
    assert update.main(yes=True) == 1
    assert installs(pypi) == [f"py-screen>={NEW}", f"py-screen=={OLD}"]
    assert f"({name})" in capsys.readouterr().err and "back" not in update.state()


def test_only_a_yes_installs(pypi, monkeypatch) -> None:
    assert update.main() == 0 and update.main(check=True, yes=True) == 0     # nobody to ask; a look
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(isatty=lambda: True, write=len, flush=int))
    for answer in ("", "n", "what"):
        monkeypatch.setattr("builtins.input", lambda _q, a=answer: a)
        assert update.main() == 0
    assert pypi.calls == []


def test_an_install_of_another_kind_is_told_what_to_run(pypi, monkeypatch, capsys) -> None:
    monkeypatch.setattr(update, "by_hand", lambda: "do it so")
    assert update.main(yes=True) == 0 and pypi.calls == []
    assert "Do it so" in capsys.readouterr().out


def test_this_checkout_is_never_replaced() -> None:
    assert "source folder" in (update.by_hand() or "")


def test_a_file_in_the_folder_is_not_run(tmp_path) -> None:
    (tmp_path / "json.py").write_text("open('ran', 'w', encoding='utf-8')", encoding="utf-8")
    r = subprocess.run(update.command("--version"), cwd=tmp_path, capture_output=True, text=True,
                       encoding="utf-8", timeout=30)
    assert r.stdout.startswith("py-screen ") and not (tmp_path / "ran").exists(), r


def test_the_daily_look_is_due_once_a_day(pypi) -> None:
    assert update.due()
    update.look()
    assert not update.due()
    update.remember(looked=time.time() - update.EVERY - 1)
    assert update.due()
    update.remember(looked=time.time() + 9999)                       # a clock set back
    assert update.due()


@pytest.mark.parametrize("on", [False, True])
def test_the_brain_looks_only_when_told_to(pypi, monkeypatch, on) -> None:
    asked = []

    async def scene() -> None:
        async def look(*argv, **_kw):
            asked.append(argv)
            update.remember(looked=time.time(), newest=NEW)
            return SimpleNamespace(wait=lambda: asyncio.sleep(0))

        monkeypatch.setattr(brain.asyncio, "create_subprocess_exec", look)
        monkeypatch.setattr(brain, "UPDATE_EVERY", 0.01)
        b = brain.Brain.__new__(brain.Brain)
        b.cfg, b.clients = SimpleNamespace(update_check=on), []
        b.update_to, b.update_wake, b.status_dirty = None, asyncio.Event(), False
        t = asyncio.create_task(b.update_loop())
        await asyncio.sleep(0.3)
        assert (b.update_to, b.status_dirty) == ((NEW, True) if on else (None, False))
        b.cfg.update_check, b.status_dirty = False, False             # turned off: it goes
        b.update_wake.set()
        await asyncio.sleep(0.1)
        assert b.update_to is None and b.status_dirty is on
        t.cancel()

    asyncio.run(scene())
    assert len(asked) == (1 if on else 0)                             # once, not each round


@posix
def test_the_mark_opens_the_update(tmp_path) -> None:
    from test_mouse import click
    sess = Session("update")
    sess.env.update(XDG_STATE_HOME=str(tmp_path / "state"), PYS_CONFIG=str(tmp_path / "c.py"),
                    https_proxy="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9")
    (tmp_path / "c.py").write_text("WIDGETS = []\nUPDATE_CHECK = True\n", encoding="utf-8")
    p = tmp_path / "state/pys/update.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"looked": time.time(), "newest": "99990101.1"}), encoding="utf-8")
    t = Term(PYS + ["attach"], sess.env, 100, 21)
    try:
        t.wait_until(lambda s: " ⇡  ? " in s.splitlines()[-1])
        click(t, t.text().splitlines()[-1].index("⇡"), 20)
        t.wait_for("could not read pypi.org")                         # it ran there, and says so
        t.wait_for("Enter closes this window")
    finally:
        t.close()
        sess.kill()


@posix
def test_version_and_files(tmp_path) -> None:
    sess = Session("files")
    assert sess.pys("--version").startswith("py-screen ")
    out = sess.pys("files")
    for what in ("config", "program", "running", "log", "record", "messages", "update"):
        assert f" {what} " in out, out
