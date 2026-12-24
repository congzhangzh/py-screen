"""`pys update`: is a newer py-screen out, and put it in place of this one, only when you say so.

Looking is a plain read of PyPI's public file list. pys does it when you run `pys update`, or
once a day with UPDATE_CHECK = True (off by default); otherwise it contacts nobody. PyPI sees
what any web server sees, the internet address; pys sends nothing about you or the machine.

Replacing is only for pys as `uv tool install` puts it, on Linux and macOS: elsewhere (a source
checkout, pip, uvx, a bundle, Windows, which can't replace a running program) it says what to
run. In this order, and any doubt ends it with nothing changed:
  1. the wheel built for the same system as this one, from PyPI, has the hash PyPI lists;
  2. its provenance is there and names our repository and our release workflow, and PyPA's own
     tool verifies the signature (sigstore) for exactly that file. That tool says OK to an
     empty list of signatures, so what must be there is checked here first;
  3. uv installs that version (never a source build, which would run code);
  4. what uv installed is compared, file by file, with the verified wheel's own list. A
     difference puts the old version back.
It proves who built it (our workflow, from our repository), not that it is free of mistakes,
and it doesn't cover the two small packages py-screen needs (pyte, wcwidth)."""

from __future__ import annotations

import base64
import csv
import hashlib
import importlib.metadata
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from . import about

NAME = "py-screen"
REPO = "congzhangzh/py-screen"
WORKFLOW = "release.yml"
VERIFIER = "pypi-attestations==0.0.32"
INDEX = f"https://pypi.org/simple/{NAME}/"
FILES_HOST = "files.pythonhosted.org"
EVERY = 24 * 3600                # seconds between looks with UPDATE_CHECK
TIMEOUT = 25                     # for each answer and each piece of it; tried twice
MAX_BYTES = 50 << 20
RELEASE = re.compile(r"(\d{8})\.(\d{1,4})")


class Problem(Exception):
    """Why it stopped; nothing was changed unless it says so."""


def key(version: str | None) -> tuple[int, int] | None:
    """A release's place in order (20261224.10 is after 20261224.9); None if it is none."""
    m = RELEASE.fullmatch(version or "")
    return (int(m[1]), int(m[2])) if m else None


def newer(a: str | None, b: str | None) -> bool:
    ka, kb = key(a), key(b)
    return ka is not None and kb is not None and ka > kb


def command(*args: str) -> list[str]:
    """`pys <args>` of this pys. -P: no module is taken from the folder it starts in, which may
    be anyone's."""
    return [sys.executable, "-P", "-m", "py_screen", *args]


# ---- what is installed -----------------------------------------------------------
def checkout() -> Path | None:
    repo = Path(__file__).resolve().parents[2]
    return repo if (repo / ".git").exists() else None


def running() -> str | None:
    """This code's release; a checkout's is the newest tag it contains, or its commit's day."""
    if repo := checkout():
        tag = about._git(repo, "describe", "--tags", "--abbrev=0", "HEAD")
        if not key(tag):                          # (a copy without the tags)
            tag = about._git(repo, "log", "-1", "--format=%cd", "--date=format:%Y%m%d") + ".0"
        return tag if key(tag) else None
    try:
        v = importlib.metadata.version(NAME)
    except importlib.metadata.PackageNotFoundError:
        return None
    return v if key(v) else None


def receipt() -> dict | None:
    """uv's note of how it installed this tool, None if uv didn't."""
    try:
        return tomllib.loads((Path(sys.prefix) / "uv-receipt.toml").read_text(encoding="utf-8"))["tool"]
    except (OSError, ValueError, KeyError):
        return None


def by_hand() -> str | None:
    """What to run when pys doesn't replace itself here; None when it can."""
    fresh = f"uv tool install --python 3.14 {NAME}@latest"
    if repo := checkout():
        return f"this pys runs from a source folder, which pys never changes: git -C {repo} pull"
    if {"archive-v0", "environments-v2"} & set(Path(sys.prefix).parts):
        return f"this pys runs from uvx: uvx --python 3.14 {NAME}@latest runs the newest once"
    r = receipt()
    if r is None:
        return ("this pys was not installed by uv: update it the way you installed it "
                f"(pip install -U {NAME}, or the newest bundle from https://github.com/{REPO}/releases)")
    if sys.platform == "win32":
        return f"Windows can't replace a running program: end pys, then {fresh}"
    reqs = r.get("requirements", [])
    if (len(reqs) != 1 or set(reqs[0]) - {"name", "specifier"} or reqs[0].get("name") != NAME
            or set(r) - {"requirements", "python", "entrypoints", "options"}
            or r.get("options", {}) not in ({}, {"no-build-package": [NAME]})):   # (put()'s own)
        return f"this pys was installed with options of your own: add them to {fresh}"
    if not shutil.which("uv"):
        return f"uv is not on the PATH: {fresh}"
    return None


# ---- looking ---------------------------------------------------------------------
def get(url: str, accept: str = "*/*", limit: int = MAX_BYTES) -> bytes:
    import urllib.error                           # here: the brain imports this module too, and
    import urllib.request                         # never reads the net itself
    import zlib
    from http.client import HTTPException
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": NAME,
                                               "Accept-Encoding": "gzip"})   # a seventh, on a slow line
    for again in (True, False):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                if urlsplit(r.url).scheme != "https":
                    raise Problem(f"{url} led away from https")
                data = r.read(limit + 1)
                if r.headers.get("Content-Encoding") == "gzip":
                    data = zlib.decompressobj(31).decompress(data, limit + 1)
            break
        except (OSError, HTTPException, zlib.error) as e:     # (URLError is an OSError)
            if again and not isinstance(e, urllib.error.HTTPError):
                continue
            raise Problem(f"could not read {urlsplit(url).hostname}: "
                          f"{getattr(e, 'reason', None) or e}") from None
    if len(data) > limit:
        raise Problem(f"{url} is larger than expected")
    return data


def releases() -> dict[str, list[dict]]:
    """Every release on PyPI: {version: its wheels}, without those taken back (yanked)."""
    try:
        d = json.loads(get(INDEX, "application/vnd.pypi.simple.v1+json"))
        out: dict[str, list[dict]] = {}
        for f in d["files"]:
            name = f["filename"]
            if name.endswith(".whl") and not f.get("yanked"):
                v = name.split("-")[1]
                if key(v):
                    out.setdefault(v, []).append(f)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise Problem("PyPI's answer was not what pys expects") from None
    if not out:
        raise Problem("PyPI lists no release")
    return out


def state_path() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "pys" / "update.json"


def state() -> dict:
    try:
        d = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def remember(**kw) -> None:
    p, d = state_path(), state() | kw
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d) + "\n", encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass                                      # it only saves a look


def look() -> tuple[str, dict[str, list[dict]]]:
    """(the newest release, all of them), and remember it for the mark."""
    rs = releases()
    newest = max(rs, key=key)  # type: ignore[arg-type]
    remember(looked=int(time.time()), newest=newest)
    return newest, rs


def due() -> bool:
    """The daily look is due (a clock set back counts as due)."""
    t = state().get("looked")
    return not isinstance(t, (int, float)) or not 0 <= time.time() - t < EVERY


def news(version: str) -> list[str]:
    """The first lines of what is new, from the release's page; [] if it can't be read."""
    from .config import clean
    try:
        body = json.loads(get(f"https://api.github.com/repos/{REPO}/releases/tags/{version}",
                              limit=1 << 20))["body"]
        part = body.split("**What's new**", 1)[1].split("\n**", 1)[0]
        lines = [clean(re.sub(r" \(\[`.*$", "", x[2:])) for x in part.splitlines() if x.startswith("- ")]
    except (Problem, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return []
    return lines[:4] + ([f"… and {len(lines) - 4} more"] if len(lines) > 4 else [])


# ---- checking --------------------------------------------------------------------
def tags() -> set[str]:
    """What the installed wheel was built for."""
    site = Path(__file__).resolve().parents[1]
    info = site / f"py_screen-{importlib.metadata.version(NAME)}.dist-info"
    try:
        text = (info / "WHEEL").read_text(encoding="utf-8")
    except OSError:
        return set()
    return set(re.findall(r"^Tag: (\S+)$", text, re.M))


def file_tags(filename: str) -> set[str]:
    py, abi, plat = filename.removesuffix(".whl").split("-")[-3:]
    return {f"{a}-{b}-{c}" for a in py.split(".") for b in abi.split(".") for c in plat.split(".")}


def check_provenance(raw: bytes) -> None:
    """What the verifier doesn't insist on: signatures are there, and they claim to be ours
    (it then proves the claim)."""
    want = {"kind": "GitHub", "repository": REPO, "workflow": WORKFLOW}
    try:
        bundles = json.loads(raw)["attestation_bundles"]
        good = (isinstance(bundles, list) and bundles and all(
            isinstance(b["attestations"], list) and b["attestations"]
            and {k: b["publisher"].get(k) for k in want} == want for b in bundles))
    except (ValueError, KeyError, TypeError, AttributeError):
        good = False
    if not good:
        raise Problem("the new version's signature is missing or not ours")


def verified_wheel(version: str, files: list[dict], tmp: Path) -> Path:
    """The wheel of that version for this system, downloaded and proved to be ours."""
    mine = tags()
    fit = [f for f in files if mine and file_tags(f["filename"]) == mine]
    if len(fit) != 1:
        raise Problem(f"{version} has no package for this system yet")
    f = fit[0]
    name, url, want = f["filename"], f["url"], f["hashes"].get("sha256")
    u = urlsplit(url)
    if (u.scheme, u.hostname) != ("https", FILES_HOST) or not re.fullmatch(r"[\w.+-]+", name):
        raise Problem("PyPI's answer names an odd place for the package")
    data = get(url)
    if hashlib.sha256(data).hexdigest() != want:
        raise Problem("the package is not the one PyPI lists (its checksum differs)")
    prov = get(f"https://pypi.org/integrity/{NAME}/{version}/{name}/provenance", limit=1 << 20)
    check_provenance(prov)
    whl, pf = tmp / name, tmp / "provenance.json"
    whl.write_bytes(data)
    pf.write_bytes(prov)
    r = uv("tool", "run", VERIFIER, "verify", "pypi", "--repository", f"https://github.com/{REPO}",
           "--provenance-file", str(pf), str(whl))
    if r.returncode:
        raise Problem(f"the new version's signature could not be verified:\n{r.stdout[-600:].strip()}")
    return whl


def record(whl: Path) -> dict[str, str]:
    """{file: sha256} as the wheel's own list has it, each checked against the wheel's content."""
    import zipfile
    out = {}
    with zipfile.ZipFile(whl) as z:
        listed = next(n for n in z.namelist() if n.endswith(".dist-info/RECORD"))
        for path, digest, _ in csv.reader(io.StringIO(z.read(listed).decode("utf-8"))):
            if path == listed:
                continue
            if digest != "sha256=" + _b64(z.read(path)):
                raise Problem("the package's own list of files is wrong")
            out[path] = digest
    return out


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def installed_differs(rec: dict[str, str], site: Path) -> str | None:
    """The first file that isn't the verified wheel's, or a module it doesn't have."""
    for path, digest in rec.items():
        try:
            if digest != "sha256=" + _b64((site / path).read_bytes()):
                return path
        except OSError:
            return path
    own = f"py_screen-{importlib.metadata.version(NAME)}.dist-info"
    with (site / own / "RECORD").open(encoding="utf-8", newline="") as f:
        for path, *_ in csv.reader(f):            # (uv adds its own notes and the commands)
            if path not in rec and path.split("/")[0] not in (own, ".."):
                return path
    for p in (site / "py_screen").rglob("*"):
        rel = p.relative_to(site).as_posix()
        if p.is_file() and "__pycache__" not in p.parts and rel not in rec:
            return rel
    return None


# ---- replacing -------------------------------------------------------------------
def uv(*args: str, env: dict | None = None, limit: int = 300) -> subprocess.CompletedProcess:
    exe = shutil.which("uv")
    if exe is None:
        raise Problem("uv is not on the PATH")
    try:
        return subprocess.run([exe, *args], env=dict(os.environ, **(env or {})), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                              errors="replace", timeout=limit)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem(f"uv: {e}") from None


def put(spec: str) -> subprocess.CompletedProcess:
    # where this pys and its commands are, whatever the environment names now
    env = {"UV_TOOL_DIR": str(Path(sys.prefix).parent)}
    if cmds := (receipt() or {}).get("entrypoints"):
        env["UV_TOOL_BIN_DIR"] = str(Path(cmds[0]["install-path"]).parent)
    return uv("tool", "install", "--python", f"{sys.version_info[0]}.{sys.version_info[1]}",
              "--refresh-package", NAME, "--no-build-package", NAME, f"{NAME}{spec}",
              env=env, limit=1800)   # uv ends a dead download itself; never cut it off half-way


def replace(version: str, files: list[dict], old: str) -> None:
    """Put version in place of old, proved before and after. ">=" and not "==": uv keeps an
    exact version as a pin, and `uv tool upgrade` would then never move it again."""
    import tempfile
    site = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="pys-update-") as d:
        rec = record(verified_wheel(version, files, Path(d)))
    print("The signature is right: built by py-screen's own release workflow. Installing…", flush=True)
    r = put(f">={version}" if newer(version, old) else f"=={version}")
    if r.returncode:
        raise Problem(f"uv could not install it:\n{r.stdout[-600:].strip()}")
    if bad := installed_differs(rec, site):
        back = put(f"=={old}")
        raise Problem(f"what uv installed is not the package pys checked ({bad}). " +
                      (f"{old} is back in place." if not back.returncode else
                       f"Putting {old} back failed too: uv tool install --python 3.14 {NAME}=={old}"))
    remember(back=old)


def ask(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Nothing changed: there is no one to ask here (--yes answers).")
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def run(check: bool, yes: bool, back: bool) -> int:
    have = running()
    if back:
        to = state().get("back")
        if hint := by_hand():
            raise Problem(hint)
        if not have or not key(to) or to == have:
            raise Problem("there is no earlier version to go back to")
        files = releases().get(to)
        if not files:
            raise Problem(f"PyPI has no {to} any more")
        if ask(f"Go back from {have} to {to}?", yes):
            replace(to, files, have)
            print(f"{to} is in place. Prefix R (or `pys reload`) loads it; your windows stay.")
        return 0
    newest, rs = look()
    print(f"installed: {about.version()}\nnewest:    {newest}")
    if have and not newer(newest, have):
        print("You have the newest one. If pys still shows its mark, prefix R loads it.")
        return 0
    for x in news(newest):
        print(f"  - {x}")
    print(f"  https://github.com/{REPO}/releases/tag/{newest}")
    if hint := by_hand():
        print(hint[0].upper() + hint[1:])
        return 0
    if check or not have:
        print("`pys update` installs it.")
        return 0
    if ask("Install it now? Your windows and what runs in them stay.", yes):
        replace(newest, rs[newest], have)
        print(f"{newest} is in place. Prefix R (or `pys reload`) loads it; your windows stay.\n"
              "What starts and keeps the windows is renewed when pys itself next starts.\n"
              f"`pys update --back` puts {have} back.")
    return 0


def main(check: bool = False, yes: bool = False, back: bool = False, window: bool = False) -> int:
    try:
        rc = run(check, yes, back)
    except Problem as e:
        print(f"pys update: {e}", file=sys.stderr)
        rc = 1
    if window:                                    # its own window, opened by the mark
        try:
            input("\nEnter closes this window. ")
        except (EOFError, KeyboardInterrupt):
            pass
    return rc


def quiet_look() -> int:
    """The daily look, in a process of its own: the brain only reads what it left."""
    try:
        look()
    except Problem as e:
        remember(looked=int(time.time()))         # no network: tomorrow again, no word
        print(f"pys: update look: {e}", file=sys.stderr)
    return 0
